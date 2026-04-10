"""
Extraction pipelines — transaction and statement processing orchestration.
"""

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Union

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from database import Extraction
from models import (
    StatementExtractionResponse,
    StatementDebugResponse,
    StatementResult,
    Transaction,
    TransactionDebugResponse,
    TransactionExtractionResponse,
)
from pdf_utils import extract_pdf_metadata, pdf_extract_text, pdf_to_images_b64, validate_pdf_magic_bytes
from qwen_client import call_qwen_statement, call_qwen_transactions, verify_extraction_with_llm
from validation import validate_statement, validate_transactions_v2

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
# Post-processing helpers
# ------------------------------------------------------------------ #
def _clean_valor(v: str) -> str:
    """Strip trailing sub-account suffix (-000) and leading zeros from Valor."""
    v = re.sub(r'-\d{3}$', '', v)
    return v.lstrip("0") or "0"


def _postprocess_bankname(name: str) -> str:
    """Normalize bank name for known patterns."""
    name = name.replace("+", " & ")
    name = name.replace(" Co.", "")
    if "Bodmer" in name and "Banquiers" not in name:
        name += ", Banquiers"
    if "Alpha RHEINTAL Bank" in name and "AG" not in name:
        name += " AG"
    return name


_RE_VALOR_LABEL = re.compile(
    r'(?:'
    r'Valor(?:ennummer)?|Val\.?\s*Nr\.?|Wertpapier-Nr\.?'
    r'|Sec\.?\s*-?\s*no\.?'
    r')\s*[:\.]?\s*(\d[\d\s]*\d|\d)',
    re.IGNORECASE,
)

_RE_VALOR_TK = re.compile(r'TK\s+0*(\d+?)-\d{3}')


def _find_valors_in_text(pdf_text: str) -> list[str]:
    """Extract all Valor numbers from PDF text by label matching."""
    matches = _RE_VALOR_LABEL.findall(pdf_text)
    matches += _RE_VALOR_TK.findall(pdf_text)
    return [m.replace(" ", "").lstrip("0") or "0" for m in matches]


# ------------------------------------------------------------------ #
# UC1 — Transaction extraction pipeline
# ------------------------------------------------------------------ #
async def run_transaction_extraction(
    file: UploadFile,
    db: AsyncSession,
    include_raw: bool = False,
) -> Union[TransactionExtractionResponse, TransactionDebugResponse]:
    request_id = str(uuid.uuid4())

    pdf_bytes = await file.read()
    validate_pdf_magic_bytes(pdf_bytes)
    log.info("pdf_validated", extra={"fields": {
        "event": "pdf_validated", "request_id": request_id,
        "filename": file.filename, "size_bytes": len(pdf_bytes),
    }})

    metadata = extract_pdf_metadata(pdf_bytes)
    images = pdf_to_images_b64(pdf_bytes)
    if not images:
        raise HTTPException(status_code=400, detail="PDF contains no pages")

    pdf_text = pdf_extract_text(pdf_bytes)

    raw_reply, raw_transactions = await call_qwen_transactions(images, pdf_text=pdf_text)

    # LLM verification pass
    raw_transactions = await verify_extraction_with_llm(raw_transactions, pdf_text, images)

    # Valor fallback: fill missing Valors from PDF text
    valors = _find_valors_in_text(pdf_text)
    if valors:
        for txn in raw_transactions:
            for mov in txn.get("Movements", []):
                instrument = mov.get("Instrument")
                if instrument:
                    refs = instrument.get("References", [])
                    valor_ref = next((r for r in refs if r.get("Key") == "Valor"), None)
                    if valor_ref and not valor_ref.get("Value"):
                        valor_ref["Value"] = valors[0]
                    elif not valor_ref:
                        refs.append({"Key": "Valor", "Value": valors[0]})
                        instrument["References"] = refs
            si = txn.get("SubjectInstrument")
            if si:
                refs = si.get("References", [])
                valor_ref = next((r for r in refs if r.get("Key") == "Valor"), None)
                if valor_ref and not valor_ref.get("Value"):
                    valor_ref["Value"] = valors[0]
                elif not valor_ref:
                    refs.append({"Key": "Valor", "Value": valors[0]})
                    si["References"] = refs

    # Post-process: clean Valor numbers
    for txn in raw_transactions:
        for mov in txn.get("Movements", []):
            for ref in mov.get("Instrument", {}).get("References", []):
                if ref.get("Key") == "Valor" and ref.get("Value"):
                    ref["Value"] = _clean_valor(ref["Value"])
        si = txn.get("SubjectInstrument")
        if si:
            for ref in si.get("References", []):
                if ref.get("Key") == "Valor" and ref.get("Value"):
                    ref["Value"] = _clean_valor(ref["Value"])

    transactions = [Transaction(**t) if isinstance(t, dict) else t for t in raw_transactions]

    log.info("extraction_complete", extra={"fields": {
        "event": "extraction_complete", "request_id": request_id,
        "transaction_count": len(transactions),
    }})

    validation = validate_transactions_v2(transactions)
    log.info("validation_done", extra={"fields": {
        "event": "validation_done", "request_id": request_id,
        "passed": validation.passed, "failed": validation.failed,
    }})

    if include_raw:
        response = TransactionDebugResponse(
            metadata=metadata, transactions=transactions,
            validation=validation, raw_model_response=raw_reply,
        )
    else:
        response = TransactionExtractionResponse(
            metadata=metadata, transactions=transactions, validation=validation,
        )

    row = Extraction(
        filename=file.filename or "unknown.pdf",
        pdf_data=pdf_bytes,
        result=response.model_dump(),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    response.id = str(row.id)
    response.created_at = row.created_at.isoformat()

    log.info("db_saved", extra={"fields": {
        "event": "db_saved", "request_id": request_id, "extraction_id": str(row.id),
    }})
    return response


# ------------------------------------------------------------------ #
# UC2 — Statement extraction pipeline
# ------------------------------------------------------------------ #
async def run_statement_extraction(
    file: UploadFile,
    db: AsyncSession,
    include_raw: bool = False,
) -> Union[StatementExtractionResponse, StatementDebugResponse]:
    request_id = str(uuid.uuid4())

    pdf_bytes = await file.read()
    validate_pdf_magic_bytes(pdf_bytes)
    log.info("pdf_validated", extra={"fields": {
        "event": "pdf_validated", "request_id": request_id,
        "filename": file.filename, "size_bytes": len(pdf_bytes),
    }})

    metadata = extract_pdf_metadata(pdf_bytes)
    all_images = pdf_to_images_b64(pdf_bytes)
    if not all_images:
        raise HTTPException(status_code=400, detail="PDF contains no pages")

    # First page only at 150 DPI for statement header
    stmt_images = pdf_to_images_b64(pdf_bytes, dpi=150)[:1]
    pdf_text = pdf_extract_text(pdf_bytes, max_pages=1)

    raw_reply, raw_statement = await call_qwen_statement(stmt_images, pdf_text=pdf_text)

    statement = StatementResult(**raw_statement) if isinstance(raw_statement, dict) else raw_statement
    statement.createdby = "DYDON"
    statement.processingdate = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M:%S")

    # Post-process bank name
    statement.Bankname = _postprocess_bankname(statement.Bankname)

    # Override Pages with actual PDF page count
    total_pages = str(len(all_images))
    for item in statement.Items:
        item.Pages = total_pages

    log.info("extraction_complete", extra={"fields": {
        "event": "extraction_complete", "request_id": request_id,
        "endpoint": "statement", "items": len(statement.Items),
    }})

    validation = validate_statement(statement)

    if include_raw:
        response = StatementDebugResponse(
            metadata=metadata, statement=statement,
            validation=validation, raw_model_response=raw_reply,
        )
    else:
        response = StatementExtractionResponse(
            metadata=metadata, statement=statement, validation=validation,
        )

    row = Extraction(
        filename=file.filename or "unknown.pdf",
        pdf_data=pdf_bytes,
        result=response.model_dump(),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    response.id = str(row.id)
    response.created_at = row.created_at.isoformat()

    log.info("db_saved", extra={"fields": {
        "event": "db_saved", "request_id": request_id, "extraction_id": str(row.id),
    }})
    return response
