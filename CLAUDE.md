# Bank Document OCR Extractor API

## Overview
Extracts structured financial data from Swiss bank PDF documents using the Qwen 3.5-27b vision model, exposed via FastAPI.

## Architecture

### V1 (`app.py`) — Single Endpoint
- `POST /extract` with DocumentType dropdown (Transaction/Statement)
- Original version with basic OCR pipeline

### V2 (`app_v2.py`) — Two Endpoints (Primary)
- `POST /extract/transactions` (UC1) — Full transaction extraction from any bank PDF
- `POST /extract/statement` (UC2) — Statement header/metadata extraction
- No document type selection needed — endpoints are purpose-specific
- Debug variants available at `/extract/transactions/debug` and `/extract/statement/debug`

### Shared Modules
- `database.py` — Async SQLAlchemy + asyncpg, PostgreSQL at 142.132.129.157:30300/cls_poc, table `doc_extractor.extractions`
- `json_logger.py` — Grafana/Loki structured JSON logging

## Key Technical Decisions

### Hybrid Text+Image Extraction
PDF selectable text is extracted via PyMuPDF and sent alongside rendered images to Qwen. The prompt instructs the model to TRUST THE TEXT over vision for exact characters (ISINs, account numbers, dates). This dramatically improves accuracy for exact-match fields.

### LLM Verification Pass
A second Qwen call cross-checks extracted JSON against PDF text, catching OCR misreads in ISINs, Valors, dates, and amounts.

### ISIN Luhn Checksum Validation
Full ISO 7812 Luhn checksum computation validates extracted ISINs.

### Interest vs Coupon Rule
German document language -> StandardizedCode "Coupon", English -> "Interest"

### Statement Endpoint Limits
First page only at 150 DPI to stay within Qwen's 32K context window. Pages field overridden with actual PDF page count.

### Valor Zero Stripping
Leading zeros stripped from Valor numbers in post-processing.

## Environment Variables
- `VLLM_BASE_URL` — Qwen API base (default: `https://nlp-gpu.dydon.net/ollama-api`)
- `VLLM_MODEL` — Model name (default: `qwen-3.5-27b`)
- `VLLM_MAX_RETRIES` — Retry count (default: 2)
- `DATABASE_URL` — PostgreSQL connection string
- `SERVICE_NAME` — Logging service name (default: `ocr-service`)

## Running
```bash
# V2 (primary)
uvicorn app_v2:app --host 0.0.0.0 --port 8001

# V1 (legacy)
uvicorn app:app --host 0.0.0.0 --port 8000
```

## Testing
- `test_all_v2.py` — Batch test all PDFs through the API, reports OK/WARN/FAIL
- `test_compare_v2.py` — Field-by-field comparison against ground truth example JSONs

Test data should be in `rule based/` folder organized by bank name.

## Qwen Parameters
temperature=0.1, top_p=0.95, repetition_penalty=1.05, max_tokens=16384

## Supported Banks
Alpha Rheintal, Alpha Rheintal 2024, Bank Frick, Julius Bar, LGT, Rahn und Bodmer, UBS

## StandardizedCodes
- 107+3 BookingStandardizedCodes (embedded in app_v2.py)
- 58+6 AmountStandardizedCodes (embedded in app_v2.py)
