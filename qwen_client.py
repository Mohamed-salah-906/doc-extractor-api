"""
Qwen API client — shared call logic, transaction/statement extraction, LLM verification.
"""

import json
import logging

import httpx
from fastapi import HTTPException

from config import HEADERS, VLLM_BASE_URL, VLLM_MAX_RETRIES, VLLM_MAX_TOKENS, VLLM_MODEL, VLLM_TEMPERATURE
from pdf_utils import extract_json_from_text
from prompts import STATEMENT_SYSTEM_PROMPT, TRANSACTION_SYSTEM_PROMPT, VERIFICATION_PROMPT

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
# Shared Qwen API call (async, with retries)
# ------------------------------------------------------------------ #
async def _call_qwen_raw(
    images_b64: list[str],
    system_prompt: str,
    user_text: str,
) -> tuple[str, str]:
    """Send images + prompt to Qwen, return (raw_reply, extracted_json_str)."""
    content: list[dict] = []
    for b64 in images_b64:
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
        )
    content.append({"type": "text", "text": user_text})

    payload = {
        "model": VLLM_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
        "max_tokens": VLLM_MAX_TOKENS,
        "temperature": VLLM_TEMPERATURE,
        "top_p": 0.95,
        "repetition_penalty": 1.05,
        "chat_template_kwargs": {"enable_thinking": False},
    }

    last_error = None
    for attempt in range(VLLM_MAX_RETRIES + 1):
        log.info("qwen_call_start", extra={"fields": {
            "event": "qwen_call_start", "attempt": attempt + 1,
            "model": VLLM_MODEL, "pages": len(images_b64),
        }})

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=10.0, read=300.0, write=10.0, pool=10.0),
                verify=False,
            ) as client:
                resp = await client.post(
                    f"{VLLM_BASE_URL}/v1/chat/completions",
                    headers=HEADERS,
                    json=payload,
                )
        except httpx.TimeoutException:
            last_error = "Qwen API request timed out"
            log.error("qwen_call_timeout", extra={"fields": {
                "event": "qwen_call_timeout", "attempt": attempt + 1,
            }})
            if attempt < VLLM_MAX_RETRIES:
                continue
            raise HTTPException(status_code=504, detail=last_error)

        if 400 <= resp.status_code < 500:
            raise HTTPException(
                status_code=502,
                detail=f"Qwen API client error {resp.status_code}: {resp.text[:300]}",
            )

        if resp.status_code != 200:
            last_error = f"Qwen API error {resp.status_code}: {resp.text[:300]}"
            log.error("qwen_call_failed", extra={"fields": {
                "event": "qwen_call_failed", "attempt": attempt + 1,
                "status_code": resp.status_code,
            }})
            if attempt < VLLM_MAX_RETRIES:
                continue
            raise HTTPException(status_code=502, detail=last_error)

        try:
            api_json = resp.json()
            raw_reply = api_json["choices"][0]["message"]["content"]
        except (KeyError, IndexError, json.JSONDecodeError) as exc:
            last_error = f"Unexpected Qwen API response structure: {exc}"
            log.error("qwen_response_parse_failed", extra={"fields": {
                "event": "qwen_response_parse_failed", "attempt": attempt + 1,
            }})
            if attempt < VLLM_MAX_RETRIES:
                continue
            raise HTTPException(status_code=502, detail=last_error)

        log.info("qwen_call_done", extra={"fields": {
            "event": "qwen_call_done", "attempt": attempt + 1,
            "reply_length": len(raw_reply),
        }})

        json_str = extract_json_from_text(raw_reply)
        try:
            json.loads(json_str)
        except json.JSONDecodeError as exc:
            last_error = f"Model returned unparseable JSON: {exc}"
            log.error("json_parse_failed", extra={"fields": {
                "event": "json_parse_failed", "attempt": attempt + 1,
            }})
            if attempt < VLLM_MAX_RETRIES:
                continue
            raise HTTPException(
                status_code=422,
                detail=f"{last_error}\n---\n{raw_reply[:800]}",
            )

        return raw_reply, json_str

    raise HTTPException(status_code=502, detail=last_error or "Qwen call failed after retries")


# ------------------------------------------------------------------ #
# Transaction extraction
# ------------------------------------------------------------------ #
async def call_qwen_transactions(images_b64: list[str], pdf_text: str = "") -> tuple[str, list[dict]]:
    """Extract transactions from document images + embedded text."""
    user_text = (
        "Extract all financial transactions from the above bank document. "
        "Return ONLY a valid JSON array of transaction objects matching the schema exactly. "
        "Use ISO 8601 dates (YYYY-MM-DD) or null. "
        "Do NOT mask portfolio or account numbers — use the real values. "
        "Do NOT wrap the JSON in markdown fences or add any explanation."
    )
    if pdf_text:
        user_text += (
            "\n\nIMPORTANT: Below is the exact text extracted from the PDF. "
            "Use this text as the authoritative source for all numbers (Valor, ISIN, dates, amounts, "
            "portfolio numbers, account numbers, references). The image is for layout context only. "
            "If the extracted text and image disagree on a character, TRUST THE TEXT.\n\n"
            f"=== EXTRACTED PDF TEXT ===\n{pdf_text}\n=== END TEXT ==="
        )
    raw_reply, json_str = await _call_qwen_raw(images_b64, TRANSACTION_SYSTEM_PROMPT, user_text)
    parsed = json.loads(json_str)
    if isinstance(parsed, dict):
        parsed = parsed.get("transactions", [parsed])
    return raw_reply, parsed


# ------------------------------------------------------------------ #
# LLM verification pass
# ------------------------------------------------------------------ #
async def verify_extraction_with_llm(
    transactions: list[dict], pdf_text: str, images_b64: list[str]
) -> list[dict]:
    """Send extraction result back to LLM for verification against PDF text."""
    if not pdf_text:
        return transactions

    user_text = (
        f"Here is the extracted JSON:\n{json.dumps(transactions, indent=2)}\n\n"
        f"Here is the exact PDF text:\n{pdf_text}\n\n"
        "Verify every field against the PDF text. Fix any errors. "
        "Return ONLY the corrected JSON array."
    )

    try:
        raw_reply, json_str = await _call_qwen_raw(
            images_b64[:1], VERIFICATION_PROMPT, user_text
        )
        corrected = json.loads(json_str)
        if isinstance(corrected, dict):
            corrected = corrected.get("transactions", [corrected])
        if isinstance(corrected, list) and len(corrected) > 0:
            log.info("verification_applied", extra={"fields": {
                "event": "verification_applied",
                "original_count": len(transactions),
                "corrected_count": len(corrected),
            }})
            return corrected
    except Exception as e:
        log.warning("verification_failed", extra={"fields": {
            "event": "verification_failed", "error": str(e)[:200],
        }})

    return transactions  # fallback to original if verification fails


# ------------------------------------------------------------------ #
# Statement extraction
# ------------------------------------------------------------------ #
async def call_qwen_statement(images_b64: list[str], pdf_text: str = "") -> tuple[str, dict]:
    """Extract statement header from document images + embedded text."""
    user_text = (
        "Extract the statement header and metadata from the above bank document. "
        "Return ONLY a valid JSON object matching the schema exactly. "
        "Do NOT extract individual transactions. "
        "Use DD.MM.YYYY date format. "
        "Do NOT wrap the JSON in markdown fences or add any explanation."
    )
    if pdf_text:
        user_text += (
            "\n\nIMPORTANT: Below is the exact text extracted from the PDF. "
            "Use this text as the authoritative source for all identifiers (IBAN, account numbers, "
            "portfolio numbers, customer names, dates). The image is for layout context only. "
            "If the extracted text and image disagree, TRUST THE TEXT.\n\n"
            f"=== EXTRACTED PDF TEXT ===\n{pdf_text}\n=== END TEXT ==="
        )
    raw_reply, json_str = await _call_qwen_raw(images_b64, STATEMENT_SYSTEM_PROMPT, user_text)
    parsed = json.loads(json_str)
    if isinstance(parsed, list) and len(parsed) == 1:
        parsed = parsed[0]
    return raw_reply, parsed
