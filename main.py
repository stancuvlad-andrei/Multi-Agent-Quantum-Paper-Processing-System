import os
import time
from pathlib import Path
from google import genai
from google.genai import types

from rag_engine import PaperRAG

# Initialize client
api_key = os.environ.get("GEMINI_API_KEY")
client = genai.Client(api_key=api_key) if api_key else genai.Client()
MODEL_ID = "gemini-3.8-flash"

BASE_DIR = Path(__file__).parent
AGENTS_DIR = BASE_DIR / "Agents"
PAPERS_DIR = BASE_DIR / "Papers"
RESULTS_DIR = BASE_DIR / "Results"

def load_agent_prompt(filename: str) -> str:
    return (AGENTS_DIR / filename).read_text(encoding="utf-8")

def run_agent(system_md: str, user_content: str, max_retries=5) -> str:
    delay = 2
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=MODEL_ID,
                contents=user_content,
                config=types.GenerateContentConfig(
                    system_instruction=system_md,
                    temperature=0.1,
                ),
            )
            return response.text.strip()
        except Exception as e:
            if attempt == max_retries - 1:
                raise e
            print(f"Server busy (503/Rate limit). Retrying in {delay}s... (Attempt {attempt+1}/{max_retries})")
            time.sleep(delay)
            delay *= 2

def process_papers(skip_existing: bool = True):
    rag = PaperRAG()

    if RESULTS_DIR.is_file():
        RESULTS_DIR.unlink()
    RESULTS_DIR.mkdir(exist_ok=True)

    abstract_md = load_agent_prompt("02_abstract_extractor.md")
    keywords_md = load_agent_prompt("03_keyword_extractor.md")
    questions_md = load_agent_prompt("04_open_questions_extractor.md")
    compiler_md = load_agent_prompt("05_txt_compiler.md")

    for pdf_file in sorted(PAPERS_DIR.glob("*.pdf")):
        # 1. Index once into rag_store/vector_db.json (skips automatically if already indexed)
        rag.index_pdf(pdf_file)

        out_path = RESULTS_DIR / f"{pdf_file.stem}_results.txt"
        if skip_existing and out_path.exists():
            print(f"Skipping extraction for {pdf_file.name} ({out_path.name} already exists).")
            continue

        print(f"Processing via RAG: {pdf_file.name}...")

        # 2. Retrieve only the relevant chunks from the RAG vector store
        header_ctx = rag.retrieve("paper title authors abstract summary", paper_name=pdf_file.name, top_k=3)
        keywords_ctx = rag.retrieve("keywords index terms core technical concepts", paper_name=pdf_file.name, top_k=3)
        questions_ctx = rag.retrieve("open questions limitations future work challenges", paper_name=pdf_file.name, top_k=5)

        # 3. Specialist Agents extract target sections from retrieved chunks
        abstract = run_agent(abstract_md, header_ctx)
        keywords = run_agent(keywords_md, keywords_ctx)
        open_questions = run_agent(questions_md, questions_ctx)

        # 4. Compiler Agent formats the final .txt output
        combined_input = (
            f"SOURCE FILE: {pdf_file.name}\n\n"
            f"HEADER & METADATA CONTEXT:\n{header_ctx}\n\n"
            f"EXTRACTED ABSTRACT:\n{abstract}\n\n"
            f"EXTRACTED KEYWORDS:\n{keywords}\n\n"
            f"EXTRACTED OPEN QUESTIONS:\n{open_questions}"
        )
        final_txt = run_agent(compiler_md, combined_input)

        out_path.write_text(final_txt, encoding="utf-8")
        print(f"Saved -> {out_path}")

if __name__ == "__main__":
    process_papers(skip_existing=True)