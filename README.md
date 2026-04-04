# Bank Document OCR Extractor API

## Quick Setup (New Laptop)

### 1. Clone the repo
```bash
git clone https://github.com/Mohamed-salah-906/doc-extractor-api.git
cd doc-extractor-api
```

### 2. Install dependencies
```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
```

### 3. Restore test data
Copy the `rule based/` folder (with all bank PDFs and example JSONs) into the project root. This folder was too large for git and needs to be copied manually from your original source.

Expected structure:
```
rule based/
  Alpha Rheintal/          # PDFs
  Alpha Rheintal 2024/     # PDFs
  Bank Frick/              # PDFs
  Julius Bar/              # PDFs (Julius Baer)
  LGT/                     # PDFs
  Rahn und Bodmer/         # PDFs
  UBS/                     # PDFs
  Use case 1/Examples/     # Ground truth JSONs for transactions
  Use case 2/Examples/     # Ground truth JSONs for statements
```

### 4. Run the server
```bash
# V2 (primary - two endpoints)
uvicorn app_v2:app --host 0.0.0.0 --port 8001

# V1 (legacy - single endpoint)
uvicorn app:app --host 0.0.0.0 --port 8000
```

### 5. Test
- Open Swagger UI: http://localhost:8001/docs
- Batch test: `python test_all_v2.py`
- Accuracy comparison: `python test_compare_v2.py`

## What's What
| File | Purpose |
|------|---------|
| `app_v2.py` | V2 API — two endpoints, hybrid text+image, LLM verification |
| `app.py` | V1 API — single endpoint (legacy, needs updating) |
| `database.py` | Async PostgreSQL layer |
| `json_logger.py` | Structured logging for Grafana/Loki |
| `test_all_v2.py` | Batch test all PDFs |
| `test_compare_v2.py` | Field-by-field comparison vs ground truth |
| `CLAUDE.md` | Full project context for Claude Code sessions |

## Pending Work
- Restore the `rule based/` folder with all PDFs
- Re-run `test_compare_v2.py` to verify accuracy with hybrid+verification improvements
- The V1 `app.py` on disk is the old version — needs to be updated or replaced
