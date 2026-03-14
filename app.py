#!/usr/bin/env python3
"""
Bank Document OCR Extractor API

Extracts structured financial transaction data from Swiss bank PDF documents
using the Qwen vision model, exposed via FastAPI with Swagger UI.

Pipeline: PDF validation → Metadata extraction → Qwen OCR → ISO/regex validation → JSON response
"""

import base64
import json
import logging
import os
import re
from datetime import date
from typing import Optional

import fitz  # PyMuPDF
import requests
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

# ------------------------------------------------------------------ #
# Configuration
# ------------------------------------------------------------------ #
VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "https://nlp-gpu.dydon.net/ollama-api")
VLLM_MODEL = os.getenv("VLLM_MODEL", "qwen3.5-27b")
VLLM_PASSWORD = os.getenv("VLLM_PASSWORD", "9u529Q2$kvL9")
VLLM_MAX_TOKENS = int(os.getenv("VLLM_MAX_TOKENS", "16384"))
VLLM_TEMPERATURE = float(os.getenv("VLLM_TEMPERATURE", "0.1"))
PDF_DPI = int(os.getenv("PDF_DPI", "200"))

HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}
if VLLM_PASSWORD:
    HEADERS["Authorization"] = f"Bearer {VLLM_PASSWORD}"


# ------------------------------------------------------------------ #
# Pydantic models — transaction schema (mirrors Schema.cs)
# ------------------------------------------------------------------ #
class InstrumentReference(BaseModel):
    Key: str
    Value: str


class Instrument(BaseModel):
    Type: str
    Name: str
    QuoteType: str
    References: list[InstrumentReference] = []


class MovementAmount(BaseModel):
    AmountCode: str
    StandardizedCode: str
    Quantity: float
    Currency: str


class Movement(BaseModel):
    Instrument: Instrument
    NetQuantity: float
    Price: Optional[float] = None
    PriceCurrency: Optional[str] = None
    Amounts: list[MovementAmount] = []


class Transaction(BaseModel):
    PortfolioNumber: str
    BookingCode: str
    StandardizedCode: str
    BookingText: str
    TradeDate: str
    BookDate: str
    ValueDate: str
    ExDate: Optional[str] = None
    Reference: str
    Movements: list[Movement] = []
    SubjectInstrument: Optional[Instrument] = None


# ------------------------------------------------------------------ #
# Pydantic models — metadata, validation, enriched responses
# ------------------------------------------------------------------ #
class PDFMetadata(BaseModel):
    title: Optional[str] = None
    author: Optional[str] = None
    subject: Optional[str] = None
    creator: Optional[str] = None
    producer: Optional[str] = None
    creation_date: Optional[str] = None
    modification_date: Optional[str] = None
    page_count: int
    file_size_bytes: int


class ValidationItem(BaseModel):
    field: str
    value: str
    rule: str
    passed: bool
    message: str


class ValidationReport(BaseModel):
    total_checks: int
    passed: int
    failed: int
    items: list[ValidationItem]


class EnrichedExtractionResponse(BaseModel):
    metadata: PDFMetadata
    transactions: list[Transaction]
    validation: ValidationReport


class EnrichedDebugResponse(BaseModel):
    metadata: PDFMetadata
    transactions: list[Transaction]
    validation: ValidationReport
    raw_model_response: str


# ------------------------------------------------------------------ #
# Constants for ISO validation
# ------------------------------------------------------------------ #
VALID_CURRENCIES = {
    "CHF", "EUR", "USD", "GBP", "JPY", "CAD", "AUD", "SEK", "NOK", "DKK",
    "HKD", "SGD", "NZD", "CNY", "INR", "BRL", "ZAR", "MXN", "KRW", "TRY",
    "PLN", "CZK", "HUF", "ILS", "THB", "TWD", "AED", "SAR", "RUB",
}

IBAN_LENGTHS = {
    "CH": 21, "LI": 21, "DE": 22, "AT": 20, "FR": 27, "IT": 27,
    "ES": 24, "GB": 22, "NL": 18, "BE": 16, "LU": 20, "IE": 22,
    "PT": 25, "FI": 18, "GR": 27, "CY": 28, "MT": 31, "SK": 24,
    "SI": 19, "EE": 20, "LV": 21, "LT": 20,
}

VALID_COUNTRY_CODES = {
    "CH", "LI", "DE", "AT", "FR", "IT", "ES", "GB", "NL", "BE", "LU",
    "IE", "PT", "FI", "GR", "CY", "MT", "SK", "SI", "EE", "LV", "LT",
    "US", "CA", "JP", "AU", "NZ", "SG", "HK", "CN", "IN", "BR", "ZA",
    "MX", "KR", "TR", "PL", "CZ", "HU", "IL", "TH", "TW", "AE", "SA",
    "SE", "NO", "DK", "RU", "XS",
}

# Compiled regex patterns
RE_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_CURRENCY = re.compile(r"^[A-Z]{3}$")
RE_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]+$")
RE_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
RE_VALOR = re.compile(r"^\d+$")
RE_REFERENCE = re.compile(r"^AUF\d{6}-\d{8}$")
RE_DECIMAL_CLEAN = re.compile(r"^-?\d+(\.\d+)?$")


# ------------------------------------------------------------------ #
# Extraction prompt
# ------------------------------------------------------------------ #
SYSTEM_PROMPT = """\
You are a financial document OCR extraction system specialised in Swiss bank statements.

Given document image(s), extract every financial transaction and return a JSON array of transaction objects.

### JSON Schema

Each transaction object MUST have this structure:

```json
{
  "PortfolioNumber": "PORTNUM",
  "BookingCode": "<original booking type, e.g. Börsenabrechnung - Kauf>",
  "StandardizedCode": "<Buy|Sell|Dividend|Coupon|Interest|Fee|Transfer|CorporateAction>",
  "BookingText": "<full descriptive text of the transaction line>",
  "TradeDate": "YYYY-MM-DD",
  "BookDate": "YYYY-MM-DD",
  "ValueDate": "YYYY-MM-DD",
  "ExDate": null,
  "Reference": "<Auftragsnummer>",
  "Movements": [
    {
      "Instrument": {
        "Type": "Security",
        "Name": "<instrument name without leading quantity/nominal>",
        "QuoteType": "<Percentage for bonds, Piece for everything else>",
        "References": [
          {"Key": "Valor", "Value": "<valor number>"},
          {"Key": "ISIN",  "Value": "<ISIN code>"}
        ]
      },
      "NetQuantity": "<positive for buy, negative for sell; nominal for bonds, units for others>",
      "Price": "<unit price or percentage price (Durchschnittskurs if given)>",
      "PriceCurrency": "<CHF|EUR|USD|...>",
      "Amounts": []
    },
    {
      "Instrument": {
        "Type": "Account",
        "Name": "Money Account <CCY>",
        "QuoteType": "Piece",
        "References": [{"Key": "Number", "Value": "ACCNUM"}]
      },
      "NetQuantity": "<Netto amount, negative for cash outflow>",
      "Price": 1.0,
      "PriceCurrency": "<CCY>",
      "Amounts": [
        {
          "AmountCode": "<original label from document>",
          "StandardizedCode": "<see mapping below>",
          "Quantity": "<signed amount>",
          "Currency": "<CCY>"
        }
      ]
    }
  ],
  "SubjectInstrument": null
}
```

### Amount StandardizedCode mapping

| Document label | StandardizedCode |
|---|---|
| Total Kurswert | Gross |
| Marchzins / Accrued interest line | Accrued Interest |
| Eidg. Umsatz Stempel | Stamp Duty |
| Börsengebühren | Exchange Fee |
| Courtage | Broker Fee |

### Rules

1. Always mask portfolio number as "PORTNUM" and account number as "ACCNUM".
2. Do NOT include "Brutto" or "Netto" as Amounts — they are computed totals.
3. Include all other fee/tax/charge lines even when their value is 0.00.
4. For bonds: QuoteType is "Percentage", NetQuantity is the nominal value (e.g. 50000).
5. For ETFs, stocks, gold bars, etc.: QuoteType is "Piece", NetQuantity is the unit count.
6. Price for bonds = Durchschnittskurs percentage; for others = unit price.
7. Dates in ISO 8601 (YYYY-MM-DD). The Heerbrugg date is both TradeDate and BookDate. Valuta is ValueDate.
8. BookingText: the full descriptive line after "Wir haben für Sie am ... gekauft/verkauft." — include nominal/quantity, coupon rate, name, maturity, Reg S, etc.
9. For the Accrued Interest AmountCode, preserve the full label from the document (e.g. "2.2588 % Marchzins für 298 Tage").
10. Return ONLY a JSON array (even for a single transaction). No markdown fences, no explanation outside the JSON.
"""


# ------------------------------------------------------------------ #
# PDF helpers
# ------------------------------------------------------------------ #
def validate_pdf_magic_bytes(pdf_bytes: bytes) -> None:
    """Reject files that are not actual PDFs (check %PDF- header)."""
    if not pdf_bytes[:5].startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail="Please upload a PDF file",
        )


def extract_pdf_metadata(pdf_bytes: bytes) -> PDFMetadata:
    """Extract metadata from a PDF using PyMuPDF."""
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
    """Render each PDF page as a base64-encoded JPEG."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    images = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi)
        img_bytes = pix.tobytes("jpeg")
        images.append(base64.b64encode(img_bytes).decode())
    doc.close()
    return images


# ------------------------------------------------------------------ #
# JSON extraction from model response
# ------------------------------------------------------------------ #
def extract_json_from_text(text: str) -> str:
    """Pull the JSON payload out of the model response, handling think tags and code fences.

    The model may emit free-form reasoning before the actual JSON.  We try every
    bracket-matched candidate and return the first one that ``json.loads`` accepts,
    preferring arrays (``[…]``) over objects (``{…}``).
    """
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()

    # Try fenced code block first
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned)
    if m:
        candidate = m.group(1).strip()
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    # Walk through every [ or { and try to parse the bracket-matched substring.
    # Prefer arrays first (we ask the model for a JSON array).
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
                            return candidate
                        except json.JSONDecodeError:
                            pass
                        break
            pos = start + 1

    return cleaned


def call_qwen(images_b64: list[str]) -> tuple[str, list[dict]]:
    """Send page images to Qwen, return (raw_reply, parsed_transactions)."""
    content: list[dict] = []
    for b64 in images_b64:
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
        )
    content.append(
        {"type": "text", "text": "Extract all transactions from the above document."}
    )

    payload = {
        "model": VLLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
        "max_tokens": VLLM_MAX_TOKENS,
        "temperature": VLLM_TEMPERATURE,
    }

    log.info(
        "Calling Qwen  model=%s  max_tokens=%d  pages=%d",
        VLLM_MODEL,
        VLLM_MAX_TOKENS,
        len(images_b64),
    )
    resp = requests.post(
        f"{VLLM_BASE_URL}/v1/chat/completions",
        headers=HEADERS,
        json=payload,
        timeout=180,
    )
    if resp.status_code != 200:
        log.error("Qwen API %d: %s", resp.status_code, resp.text[:500])
        raise HTTPException(
            status_code=502,
            detail=f"Qwen API error {resp.status_code}: {resp.text[:300]}",
        )

    raw_reply = resp.json()["choices"][0]["message"]["content"]
    log.info("Raw reply length=%d chars", len(raw_reply))

    json_str = extract_json_from_text(raw_reply)
    try:
        parsed = json.loads(json_str)
    except json.JSONDecodeError as exc:
        log.error("JSON parse failed: %s\nExtracted: %s", exc, json_str[:500])
        raise HTTPException(
            status_code=422,
            detail=f"Model returned unparseable JSON: {exc}\n---\n{raw_reply[:800]}",
        )

    if isinstance(parsed, dict):
        if "transactions" in parsed:
            parsed = parsed["transactions"]
        else:
            parsed = [parsed]

    return raw_reply, parsed


# ------------------------------------------------------------------ #
# ISO & regex validators
# ------------------------------------------------------------------ #
def _v(field: str, value: str, rule: str, passed: bool, message: str) -> ValidationItem:
    """Shorthand to build a ValidationItem."""
    return ValidationItem(field=field, value=value, rule=rule, passed=passed, message=message)


def validate_iso8601_date(value: str, field_path: str) -> ValidationItem:
    """ISO 8601 — date must be YYYY-MM-DD and represent a real calendar date."""
    if not RE_ISO_DATE.match(value):
        return _v(field_path, value, "ISO 8601", False, "Date must be YYYY-MM-DD format")
    try:
        date.fromisoformat(value)
        return _v(field_path, value, "ISO 8601", True, "Valid ISO 8601 date")
    except ValueError:
        return _v(field_path, value, "ISO 8601", False, f"Invalid calendar date: {value}")


def validate_currency(value: str, field_path: str) -> ValidationItem:
    """ISO 4217 — currency must be a known 3-letter uppercase code."""
    if not RE_CURRENCY.match(value):
        return _v(field_path, value, "ISO 4217", False, "Currency must be exactly 3 uppercase letters")
    if value not in VALID_CURRENCIES:
        return _v(field_path, value, "ISO 4217", False, f"Unknown ISO 4217 currency code: {value}")
    return _v(field_path, value, "ISO 4217", True, "Valid ISO 4217 currency")


def validate_country_code(value: str, field_path: str) -> ValidationItem:
    """ISO 3166 — country code must be a known 2-letter uppercase code."""
    code = value[:2].upper()
    if code in VALID_COUNTRY_CODES:
        return _v(field_path, code, "ISO 3166", True, f"Valid ISO 3166 country code: {code}")
    return _v(field_path, code, "ISO 3166", False, f"Unknown ISO 3166 country code: {code}")


def validate_iban(value: str, field_path: str) -> list[ValidationItem]:
    """ISO 13616 (structure) + ISO 7064 (mod-97 checksum) for IBAN."""
    results = []
    cleaned = value.replace(" ", "").upper()

    # ISO 13616 — structure
    if not RE_IBAN.match(cleaned):
        results.append(_v(field_path, value, "ISO 13616", False,
                          "IBAN must be uppercase: 2-letter country + 2 check digits + account"))
        return results

    country = cleaned[:2]
    expected_len = IBAN_LENGTHS.get(country)
    if expected_len and len(cleaned) != expected_len:
        results.append(_v(field_path, value, "ISO 13616", False,
                          f"IBAN for {country} must be {expected_len} chars, got {len(cleaned)}"))
    else:
        results.append(_v(field_path, value, "ISO 13616", True, "Valid IBAN structure"))

    # ISO 7064 — mod-97 checksum
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = ""
    for ch in rearranged:
        numeric += str(ord(ch) - ord("A") + 10) if ch.isalpha() else ch
    checksum_ok = int(numeric) % 97 == 1
    results.append(_v(field_path, value, "ISO 7064", checksum_ok,
                      "Valid IBAN checksum (mod-97)" if checksum_ok else "IBAN checksum failed (mod-97 != 1)"))
    return results


def validate_numerical_value(value: float, field_path: str) -> ValidationItem:
    """ISO 20022-9 — numerical values must use decimal point only, no thousands separators."""
    str_val = str(value)
    if RE_DECIMAL_CLEAN.match(str_val):
        return _v(field_path, str_val, "ISO 20022-9", True, "Valid decimal format (no thousands separators)")
    return _v(field_path, str_val, "ISO 20022-9", False,
              "Numerical values must use decimal point only, no thousands separators")


def validate_isin(value: str, field_path: str) -> list[ValidationItem]:
    """ISIN regex + ISO 3166 country prefix."""
    results = []
    if RE_ISIN.match(value):
        results.append(_v(field_path, value, "ISIN regex", True, "Valid ISIN format"))
    else:
        results.append(_v(field_path, value, "ISIN regex", False,
                          "ISIN must be 2-letter country + 9 alphanumeric + 1 check digit"))
    # Validate the country prefix (ISO 3166)
    results.append(validate_country_code(value, f"{field_path} (country prefix)"))
    return results


def validate_valor(value: str, field_path: str) -> ValidationItem:
    """Valor must be numeric only."""
    if RE_VALOR.match(value):
        return _v(field_path, value, "Valor regex", True, "Valid Valor (numeric only)")
    return _v(field_path, value, "Valor regex", False, "Valor must be numeric only")


def validate_reference(value: str, field_path: str) -> ValidationItem:
    """Auftragsnummer pattern: AUFyymmdd-nnnnnnnn."""
    if RE_REFERENCE.match(value):
        return _v(field_path, value, "Reference regex", True, "Valid Auftragsnummer format")
    return _v(field_path, value, "Reference regex", False,
              "Reference should match AUFyymmdd-nnnnnnnn pattern")


# ------------------------------------------------------------------ #
# Validation orchestrator
# ------------------------------------------------------------------ #
def validate_transactions(transactions: list[Transaction]) -> ValidationReport:
    """Run all ISO and regex validations across every transaction."""
    items: list[ValidationItem] = []

    for i, txn in enumerate(transactions):
        pfx = f"transactions[{i}]"

        # --- dates (ISO 8601) ---
        for date_field in ("TradeDate", "BookDate", "ValueDate"):
            items.append(validate_iso8601_date(getattr(txn, date_field), f"{pfx}.{date_field}"))
        if txn.ExDate is not None:
            items.append(validate_iso8601_date(txn.ExDate, f"{pfx}.ExDate"))

        # --- reference ---
        items.append(validate_reference(txn.Reference, f"{pfx}.Reference"))

        # --- movements ---
        for j, mov in enumerate(txn.Movements):
            mpfx = f"{pfx}.Movements[{j}]"

            # Price currency (ISO 4217)
            if mov.PriceCurrency:
                items.append(validate_currency(mov.PriceCurrency, f"{mpfx}.PriceCurrency"))

            # Price value (ISO 20022-9)
            if mov.Price is not None:
                items.append(validate_numerical_value(mov.Price, f"{mpfx}.Price"))

            # NetQuantity (ISO 20022-9)
            items.append(validate_numerical_value(mov.NetQuantity, f"{mpfx}.NetQuantity"))

            # Instrument references
            for k, ref in enumerate(mov.Instrument.References):
                rpfx = f"{mpfx}.Instrument.References[{k}]"
                if ref.Key == "ISIN":
                    items.extend(validate_isin(ref.Value, f"{rpfx}.Value"))
                elif ref.Key == "Valor":
                    items.append(validate_valor(ref.Value, f"{rpfx}.Value"))
                elif ref.Key == "IBAN":
                    items.extend(validate_iban(ref.Value, f"{rpfx}.Value"))

            # Amount currencies and quantities
            for k, amt in enumerate(mov.Amounts):
                apfx = f"{mpfx}.Amounts[{k}]"
                items.append(validate_currency(amt.Currency, f"{apfx}.Currency"))
                items.append(validate_numerical_value(amt.Quantity, f"{apfx}.Quantity"))

        # --- subject instrument ---
        if txn.SubjectInstrument:
            for k, ref in enumerate(txn.SubjectInstrument.References):
                rpfx = f"{pfx}.SubjectInstrument.References[{k}]"
                if ref.Key == "ISIN":
                    items.extend(validate_isin(ref.Value, f"{rpfx}.Value"))
                elif ref.Key == "Valor":
                    items.append(validate_valor(ref.Value, f"{rpfx}.Value"))

    passed = sum(1 for it in items if it.passed)
    return ValidationReport(
        total_checks=len(items),
        passed=passed,
        failed=len(items) - passed,
        items=items,
    )


# ------------------------------------------------------------------ #
# FastAPI app
# ------------------------------------------------------------------ #
app = FastAPI(
    title="Bank Document OCR Extractor",
    description=(
        "Upload a PDF bank document and receive structured financial "
        "transaction data extracted via the Qwen vision model.\n\n"
        "**Pipeline:** PDF validation → Metadata extraction → Qwen OCR → ISO/regex validation → JSON\n\n"
        "**Endpoints:**\n"
        "- `POST /extract` — returns metadata + transactions + validation report\n"
        "- `POST /extract/debug` — same, plus the raw model response\n"
    ),
    version="2.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["system"])
async def health():
    """Liveness check."""
    return {"status": "ok", "model": VLLM_MODEL, "endpoint": VLLM_BASE_URL}


@app.post("/extract", response_model=EnrichedExtractionResponse, tags=["extraction"])
async def extract(file: UploadFile = File(..., description="PDF bank document")):
    """Upload a PDF bank document and extract structured transaction data."""
    # 1. Read and validate PDF
    pdf_bytes = await file.read()
    validate_pdf_magic_bytes(pdf_bytes)

    # 2. Extract metadata
    metadata = extract_pdf_metadata(pdf_bytes)

    # 3. Convert to images and call Qwen
    images = pdf_to_images_b64(pdf_bytes)
    if not images:
        raise HTTPException(status_code=400, detail="PDF contains no pages")
    _, raw_transactions = call_qwen(images)

    # 4. Parse into Pydantic models
    transactions = [Transaction(**t) if isinstance(t, dict) else t for t in raw_transactions]

    # 5. Validate against ISO standards
    validation = validate_transactions(transactions)

    # 6. Return enriched response
    return EnrichedExtractionResponse(
        metadata=metadata,
        transactions=transactions,
        validation=validation,
    )


@app.post("/extract/debug", response_model=EnrichedDebugResponse, tags=["extraction"])
async def extract_debug(
    file: UploadFile = File(..., description="PDF bank document"),
):
    """Same as /extract but also returns the raw model response for debugging."""
    # 1. Read and validate PDF
    pdf_bytes = await file.read()
    validate_pdf_magic_bytes(pdf_bytes)

    # 2. Extract metadata
    metadata = extract_pdf_metadata(pdf_bytes)

    # 3. Convert to images and call Qwen
    images = pdf_to_images_b64(pdf_bytes)
    if not images:
        raise HTTPException(status_code=400, detail="PDF contains no pages")
    raw_reply, raw_transactions = call_qwen(images)

    # 4. Parse into Pydantic models
    transactions = [Transaction(**t) if isinstance(t, dict) else t for t in raw_transactions]

    # 5. Validate against ISO standards
    validation = validate_transactions(transactions)

    # 6. Return enriched response with raw model output
    return EnrichedDebugResponse(
        metadata=metadata,
        transactions=transactions,
        validation=validation,
        raw_model_response=raw_reply,
    )
