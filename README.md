# Project / Thesis Assistant

A locally hosted, pipeline-based AI assistant for context-specific compliance checking of Addis Ababa University Computer Science project reports and theses.

> **Privacy boundary:** All document processing stays strictly on the host machine (`127.0.0.1`). Zero uploaded document text, prompts, or reports leave the local environment.

## Repository Structure (Aligned with SDS Work Packages)

| Path | Work Package / Responsibility | Status |
| :--- | :--- | :--- |
| `backend/parser/` | **WP1** — Two-tier `.docx` parser (`python-docx` + `lxml`) & `ParsedDocument` model | Sprint 1 |
| `backend/rules/` | **WP1 / WP4** — YAML/JSON rule-set schema validator & deterministic rule engine | Sprint 1 |
| `backend/semantic/` | **WP2** — Local LLM & FAISS RAG semantic checks (interface stubs in Sprint 1) | Sprint 2 |
| `backend/chat/` | **WP3** — Clause-cited guideline chat assistant | Sprint 2 |
| `backend/api/` | **WP3** — FastAPI REST API, SQLite metadata store, session guard & FIFO job queue | Sprint 1 |
| `frontend/` | **WP3** — Thin browser SPA (upload, progress, advisory report) | Sprint 1 |
| `rulesets/` | **WP4** — Versioned YAML/JSON rule sets & JSON Schema (`rule_schema.json`) | Sprint 1 |
| `benchmarks/` | **WP2** — Standalone Ollama LLM benchmark (`Qwen2.5-7B`, `Mistral-7B`, `Llama-3.1-8B`) | Sprint 1 |
| `tests/` | **All** — Unit & integration tests (`pytest`) | Sprint 1 |

## Local Setup (Windows PowerShell)

```powershell
# 1. Clone the repository
git clone https://github.com/Maedotbbb/project-thesis-assistant.git
cd project-thesis-assistant

# 2. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install pinned dependencies
pip install -r requirements.txt

# 4. Copy environment configuration
Copy-Item .env.example .env

# 5. Start the FastAPI server (once Sprint 1 branch is merged/checked out)
uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` in Chromium or Firefox.

## Running Tests

```powershell
pytest -v
```

## Running the Small-Sample LLM Benchmark (Optional — Requires Local Ollama)

Install [Ollama](https://ollama.com/) and pull the Q4_K_M candidate models:

```powershell
ollama pull qwen2.5:7b-instruct-q4_K_M
ollama pull mistral:7b-instruct-v0.3-q4_K_M
ollama pull llama3.1:8b-instruct-q4_K_M

python benchmarks/llm_benchmark.py
```

## Branching Workflow

- `main` — stable scaffold and reviewed sprint milestones
- `feat/sprint1-core-pipeline` — Sprint 1 implementation (backend skeleton, parser, rule engine, thin UI, LLM benchmark)
- Subsequent sprints and team PRs branch off `main`.

## Group 24 — Department of Computer Science, Addis Ababa University

- Bemnet Eyob (`UGR/1825/16`)
- Maedot Berhanu (`UGR/1580/16`)
- Mahder Kassaw (`UGR/7047/16`)
- Siham Tewekel (`UGR/9831/16`)
- Advisor: Dr. Mesfin Kifle
