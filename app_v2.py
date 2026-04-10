"""
Bank Document OCR Extractor API — V2 (Rule-Based)

Single endpoint:
  POST /extract  — choose Process (transactions) or Stat (statement) via dropdown

Bearer token authentication required. Pipeline: PDF validation -> Metadata extraction -> Qwen OCR -> ISO/regex validation -> JSON
"""

import logging
import uuid
from contextlib import asynccontextmanager
from enum import Enum

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import API_BEARER_TOKEN, VLLM_BASE_URL, VLLM_MODEL
from database import Extraction, async_session, init_db
from extraction import run_statement_extraction, run_transaction_extraction
from json_logger import setup_logging
from models import ExtractionSummary

# ------------------------------------------------------------------ #
# Logging
# ------------------------------------------------------------------ #
setup_logging()
log = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
# FastAPI app
# ------------------------------------------------------------------ #
@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    log.info("app_started", extra={"fields": {
        "event": "app_started", "version": "2.0", "model": VLLM_MODEL,
    }})
    yield
    log.info("app_shutdown", extra={"fields": {"event": "app_shutdown"}})


app = FastAPI(
    title="Bank Document OCR Extractor V2",
    description=(
        "**V2 — Rule-Based Extraction**\n\n"
        "Single endpoint `POST /extract` with dropdown:\n"
        "- **Process** — extract full transaction data from any bank document\n"
        "- **Stat** — extract statement header/metadata\n\n"
        "Bearer token authentication required.\n\n"
        "Supports: Alpha Rheintal, Bank Frick, Julius Baer, LGT, Rahn & Bodmer, UBS, and more.\n"
    ),
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


async def get_db() -> AsyncSession:
    async with async_session() as session:
        yield session


# ------------------------------------------------------------------ #
# Authentication
# ------------------------------------------------------------------ #
security = HTTPBearer()


async def verify_token(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> HTTPAuthorizationCredentials:
    if credentials.credentials != API_BEARER_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid or missing Bearer token")
    return credentials


# ------------------------------------------------------------------ #
# Document type enum (Swagger dropdown)
# ------------------------------------------------------------------ #
class DocumentType(str, Enum):
    Process = "Process"
    Stat = "Stat"


# ------------------------------------------------------------------ #
# Endpoints
# ------------------------------------------------------------------ #
@app.get("/health", tags=["system"])
async def health():
    return {"status": "ok", "version": "2.0", "model": VLLM_MODEL, "endpoint": VLLM_BASE_URL}


@app.post("/extract", tags=["extraction"])
async def extract(
    file: UploadFile = File(..., description="PDF bank document"),
    document_type: DocumentType = Form(..., description="Choose extraction type"),
    debug: bool = Form(False, description="Include raw model response"),
    db: AsyncSession = Depends(get_db),
    _credentials: HTTPAuthorizationCredentials = Depends(verify_token),
):
    """Extract data from a bank document. Select **Process** for full transaction extraction or **Stat** for statement header/metadata."""
    if document_type == DocumentType.Process:
        return await run_transaction_extraction(file, db, include_raw=debug)
    else:
        return await run_statement_extraction(file, db, include_raw=debug)


# ------------------------------------------------------------------ #
# CRUD endpoints
# ------------------------------------------------------------------ #
@app.get("/extractions", response_model=list[ExtractionSummary], tags=["history"])
async def list_extractions(db: AsyncSession = Depends(get_db), _credentials: HTTPAuthorizationCredentials = Depends(verify_token)):
    rows = await db.execute(
        select(Extraction.id, Extraction.filename, Extraction.created_at)
        .order_by(Extraction.created_at.desc())
    )
    return [
        ExtractionSummary(id=str(r.id), filename=r.filename, created_at=r.created_at.isoformat())
        for r in rows.all()
    ]


@app.get("/extractions/{extraction_id}", tags=["history"])
async def get_extraction(extraction_id: str, db: AsyncSession = Depends(get_db), _credentials: HTTPAuthorizationCredentials = Depends(verify_token)):
    try:
        uid = uuid.UUID(extraction_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid UUID format")
    row = await db.get(Extraction, uid)
    if not row:
        raise HTTPException(status_code=404, detail="Extraction not found")
    result = row.result
    result["id"] = str(row.id)
    result["created_at"] = row.created_at.isoformat()
    return result


@app.delete("/extractions/{extraction_id}", tags=["history"])
async def delete_extraction(extraction_id: str, db: AsyncSession = Depends(get_db), _credentials: HTTPAuthorizationCredentials = Depends(verify_token)):
    try:
        uid = uuid.UUID(extraction_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid UUID format")
    row = await db.get(Extraction, uid)
    if not row:
        raise HTTPException(status_code=404, detail="Extraction not found")
    await db.delete(row)
    await db.commit()
    return {"detail": "Deleted", "id": extraction_id}
