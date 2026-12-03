from __future__ import annotations
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from rag_engine import PaperRAG

BASE_DIR = Path(__file__).parent
PAPERS_DIR = BASE_DIR / "Papers"
ARXIV_API = "http://export.arxiv.org/api/query"


def _extract_arxiv_id(query: str) -> str | None:
    match = re.search(r"(\d{4}\.\d{4,5}(?:v\d+)?)", query.strip())
    return match.group(1) if match else None


def search_arxiv(query: str, max_results: int = 1) -> list[dict]:
    arxiv_id = _extract_arxiv_id(query)
    if arxiv_id:
        params = urllib.parse.urlencode({"id_list": arxiv_id})
    else:
        params = urllib.parse.urlencode({
            "search_query": f"all:{query}",
            "start": 0,
            "max_results": max_results,
        })

    url = f"{ARXIV_API}?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "QuantumPaperAgent/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        xml_data = resp.read()

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(xml_data)
    results = []

    for entry in root.findall("atom:entry", ns):
        entry_id = entry.findtext("atom:id", default="", namespaces=ns)
        short_id = entry_id.rstrip("/").split("/")[-1]
        title = " ".join(entry.findtext("atom:title", default="", namespaces=ns).split())
        pdf_url = f"https://arxiv.org/pdf/{short_id}.pdf"
        if short_id and title:
            results.append({"id": short_id, "title": title, "pdf_url": pdf_url})

    return results


def fetch_and_index(query: str) -> Path:
    PAPERS_DIR.mkdir(exist_ok=True)
    matches = search_arxiv(query, max_results=1)
    if not matches:
        raise ValueError(f"No arXiv paper found for query: '{query}'")

    paper = matches[0]
    safe_id = paper["id"].replace("/", "_")
    pdf_path = PAPERS_DIR / f"{safe_id}.pdf"

    if pdf_path.exists():
        print(f"[Fetcher] Already downloaded: {pdf_path.name}")
    else:
        print(f"[Fetcher] Found: {paper['title']} ({paper['id']})")
        print(f"[Fetcher] Downloading -> {pdf_path.name}...")
        req = urllib.request.Request(paper["pdf_url"], headers={"User-Agent": "QuantumPaperAgent/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            pdf_path.write_bytes(resp.read())
        print(f"[Fetcher] Saved -> {pdf_path}")

    # Auto-index into the persistent RAG store
    rag = PaperRAG()
    rag.index_pdf(pdf_path)
    return pdf_path


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('Usage: python3 paper_fetcher.py "<paper title, topic, or arXiv ID>"')
        sys.exit(1)

    user_query = " ".join(sys.argv[1:])
    fetch_and_index(user_query)