import hashlib
import json
import os
import time
from pathlib import Path
import numpy as np
from pypdf import PdfReader
from google import genai

api_key = os.environ.get("GEMINI_API_KEY")
client = genai.Client(api_key=api_key) if api_key else genai.Client()
EMBED_MODEL = "gemini-embedding-001"

BASE_DIR = Path(__file__).parent
RAG_DIR = BASE_DIR / "rag_store"
DB_FILE = RAG_DIR / "vector_db.json"


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _chunk_text(text: str, chunk_size: int = 1200, overlap: int = 200) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start += chunk_size - overlap
    return chunks


def _embed_texts(texts: list[str], batch_size: int = 25) -> list[list[float]]:
    all_embeddings = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        for attempt in range(5):
            try:
                res = client.models.embed_content(
                    model=EMBED_MODEL,
                    contents=batch,
                )
                all_embeddings.extend([e.values for e in res.embeddings])
                break
            except Exception as e:
                if attempt == 4:
                    raise e
                wait_time = 62 if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e) else 2 ** attempt
                print(f"[RAG] Rate limit hit. Waiting {wait_time}s before retrying...")
                time.sleep(wait_time)
        # Pace requests to stay under 100 chunks/minute on Free Tier
        if i + batch_size < len(texts):
            time.sleep(16)
    return all_embeddings

class PaperRAG:
    def __init__(self):
        RAG_DIR.mkdir(exist_ok=True)
        if DB_FILE.exists():
            self.db = json.loads(DB_FILE.read_text(encoding="utf-8"))
        else:
            self.db = {"indexed_files": {}, "chunks": []}

    def _save(self):
        DB_FILE.write_text(json.dumps(self.db), encoding="utf-8")

    def is_indexed(self, pdf_path: Path) -> bool:
        return self.db["indexed_files"].get(pdf_path.name) == _file_hash(pdf_path)

    def index_pdf(self, pdf_path: Path) -> bool:
        """Parses and embeds a PDF only if it hasn't been indexed yet."""
        if self.is_indexed(pdf_path):
            print(f"[RAG] Skipping {pdf_path.name} (already indexed).")
            return False

        print(f"[RAG] Parsing & indexing {pdf_path.name}...")
        reader = PdfReader(str(pdf_path))
        full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        chunks = _chunk_text(full_text)
        embeddings = _embed_texts(chunks)

        # Remove old chunks if file was modified and re-indexed
        self.db["chunks"] = [c for c in self.db["chunks"] if c["source"] != pdf_path.name]

        for idx, (chunk, emb) in enumerate(zip(chunks, embeddings)):
            self.db["chunks"].append({
                "source": pdf_path.name,
                "chunk_id": idx,
                "text": chunk,
                "embedding": emb,
            })

        self.db["indexed_files"][pdf_path.name] = _file_hash(pdf_path)
        self._save()
        print(f"[RAG] Indexed {len(chunks)} chunks for {pdf_path.name}.")
        return True

    def retrieve(self, query: str, paper_name: str = None, top_k: int = 5) -> str:
        """Retrieves the top_k most relevant chunks via cosine similarity."""
        candidates = (
            [c for c in self.db["chunks"] if c["source"] == paper_name]
            if paper_name
            else self.db["chunks"]
        )
        if not candidates:
            return ""

        q_vec = np.array(_embed_texts([query])[0], dtype=np.float32)
        q_norm = np.linalg.norm(q_vec)

        scored = []
        for c in candidates:
            c_vec = np.array(c["embedding"], dtype=np.float32)
            score = float(np.dot(q_vec, c_vec) / (q_norm * np.linalg.norm(c_vec) + 1e-10))
            scored.append((score, c["text"]))

        scored.sort(key=lambda x: x[0], reverse=True)
        return "\n\n---\n\n".join(text for _, text in scored[:top_k])


if __name__ == "__main__":
    rag = PaperRAG()
    for pdf in sorted((BASE_DIR / "Papers").glob("*.pdf")):
        rag.index_pdf(pdf)

    # Quick test query
    print("\n--- TEST RETRIEVAL ---")
    print(rag.retrieve("open questions limitations future work", top_k=2)[:600])