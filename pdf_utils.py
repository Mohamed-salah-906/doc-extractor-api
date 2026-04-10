"""
PDF processing utilities — validation, metadata, image rendering, text extraction, JSON parsing.
"""

import base64
import json
import re

import fitz  # PyMuPDF
from fastapi import HTTPException

from config import PDF_DPI
from models import PDFMetadata


def validate_pdf_magic_bytes(pdf_bytes: bytes) -> None:
    if not pdf_bytes[:5].startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Please upload a PDF file")


def extract_pdf_metadata(pdf_bytes: bytes) -> PDFMetadata:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    meta = doc.metadata or {}
    page_count = len(doc)
    doc.close()
    return PDFMetadata(
        title=meta.get("title") or None,
        author=meta.get("author") or None,
        subject=meta.get("subject") or None,
        creator=meta.get("creator") or None,
        producer=meta.get("producer") or None,
        creation_date=meta.get("creationDate") or None,
        modification_date=meta.get("modDate") or None,
        page_count=page_count,
        file_size_bytes=len(pdf_bytes),
    )


def pdf_to_images_b64(pdf_bytes: bytes, dpi: int = PDF_DPI) -> list[str]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    images = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi)
        img_bytes = pix.tobytes("jpeg")
        images.append(base64.b64encode(img_bytes).decode())
    doc.close()
    return images


def pdf_extract_text(pdf_bytes: bytes, max_pages: int = 0) -> str:
    """Extract selectable text from PDF pages. Returns concatenated text."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages_to_read = doc.page_count if max_pages == 0 else min(max_pages, doc.page_count)
    parts = []
    for i in range(pages_to_read):
        page = doc[i]
        text = page.get_text().strip()
        if text:
            parts.append(f"--- Page {i + 1} ---\n{text}")
    doc.close()
    return "\n\n".join(parts)


# ------------------------------------------------------------------ #
# JSON extraction from model response
# ------------------------------------------------------------------ #
def extract_json_from_text(text: str) -> str:
    """Extract the largest valid JSON from model response text."""
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
    cleaned = cleaned.lstrip("\ufeff")

    if len(cleaned) < 10:
        return cleaned

    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned)
    if m:
        candidate = m.group(1).strip()
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict) and "transactions" in obj:
            return json.dumps(obj["transactions"])
        if isinstance(obj, (list, dict)):
            return cleaned
    except json.JSONDecodeError:
        pass

    best = None
    for open_ch, close_ch in [("[", "]"), ("{", "}")]:
        pos = 0
        while pos < len(cleaned):
            start = cleaned.find(open_ch, pos)
            if start == -1:
                break
            depth = 0
            for i in range(start, len(cleaned)):
                if cleaned[i] == open_ch:
                    depth += 1
                elif cleaned[i] == close_ch:
                    depth -= 1
                    if depth == 0:
                        candidate = cleaned[start : i + 1]
                        try:
                            json.loads(candidate)
                            if best is None or len(candidate) > len(best):
                                best = candidate
                        except json.JSONDecodeError:
                            pass
                        break
            pos = start + 1

    if best is not None:
        return best

    return cleaned
