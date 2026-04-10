#!/usr/bin/env python3
"""Batch test script for app_v2 — tests all PDFs in rule based/ folder."""

import asyncio
import glob
import json
import os
import sys
import time

import httpx

BASE = "http://localhost:8001"
AUTH_HEADERS = {"Authorization": "Bearer dydon-ocr-secret-2024"}
RULE_DIR = "DemoDocuments"

# Statement PDFs (UC2) — identified by name pattern
STATEMENT_KEYWORDS = ["kontauszug", "kontoauszug", "vermögensaufstellung", "statement"]

def is_statement(path: str) -> bool:
    name = os.path.basename(path).lower()
    return any(kw in name for kw in STATEMENT_KEYWORDS)

async def test_one(client: httpx.AsyncClient, path: str, sem: asyncio.Semaphore):
    """Test a single PDF. Returns (path, endpoint, status, detail)."""
    async with sem:
        fname = os.path.basename(path)
        bank = os.path.basename(os.path.dirname(path))

        if is_statement(path):
            doc_type = "Stat"
            endpoint = "/extract (Stat)"
        else:
            doc_type = "Process"
            endpoint = "/extract (Process)"

        try:
            with open(path, "rb") as f:
                pdf_bytes = f.read()

            start = time.time()
            resp = await client.post(
                f"{BASE}/extract",
                headers=AUTH_HEADERS,
                files={"file": (fname, pdf_bytes, "application/pdf")},
                data={"document_type": doc_type, "debug": "false"},
            )
            elapsed = time.time() - start

            if resp.status_code != 200:
                try:
                    detail = resp.json().get("detail", resp.text[:200])
                except Exception:
                    detail = resp.text[:200]
                return (bank, fname, endpoint, "FAIL", f"HTTP {resp.status_code}: {detail[:120]}", elapsed)

            data = resp.json()

            if endpoint == "/extract/transactions":
                txns = data.get("transactions", [])
                if not txns:
                    return (bank, fname, endpoint, "WARN", "0 transactions extracted", elapsed)
                codes = [f"{t.get('StandardizedCode','?')}" for t in txns]
                movs = sum(len(t.get("Movements", [])) for t in txns)
                validations = data.get("validations", {})
                v_issues = []
                for k, v in validations.items():
                    if isinstance(v, list) and v:
                        v_issues.extend(v[:2])
                detail = f"{len(txns)} txn(s) [{', '.join(codes)}], {movs} mov(s)"
                if v_issues:
                    detail += f" | WARN: {'; '.join(v_issues[:2])}"
                return (bank, fname, endpoint, "OK", detail, elapsed)
            else:
                stmt = data.get("statement", {})
                items = stmt.get("Items", [])
                if not items:
                    return (bank, fname, endpoint, "WARN", "0 items extracted", elapsed)
                it = items[0]
                detail = (
                    f"Bank={stmt.get('Bankname','?')}, "
                    f"doctyp={it.get('documenttyp','?')}, "
                    f"cust={it.get('customerName','?')[:30]}, "
                    f"pages={it.get('Pages','?')}"
                )
                return (bank, fname, endpoint, "OK", detail, elapsed)

        except httpx.TimeoutException:
            return (bank, fname, endpoint, "FAIL", "TIMEOUT (>300s)", 300.0)
        except Exception as e:
            return (bank, fname, endpoint, "FAIL", f"Exception: {str(e)[:120]}", 0.0)


async def main():
    # Collect all PDFs
    pdfs = sorted(
        glob.glob(os.path.join(RULE_DIR, "**", "*.pdf"), recursive=True)
        + glob.glob(os.path.join(RULE_DIR, "**", "*.PDF"), recursive=True)
    )
    # Deduplicate (case-insensitive on Windows)
    seen = set()
    unique = []
    for p in pdfs:
        key = os.path.normpath(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    pdfs = unique

    print(f"Found {len(pdfs)} PDFs to test\n")
    print(f"{'Bank':<22} {'File':<45} {'EP':<8} {'Status':<6} {'Time':>6}  Detail")
    print("-" * 160)

    # Semaphore to limit concurrent requests (avoid overwhelming Qwen)
    sem = asyncio.Semaphore(1)  # sequential — Qwen is single-GPU

    results = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=300.0, write=10.0, pool=10.0)
    ) as client:
        for pdf in pdfs:
            result = await test_one(client, pdf, sem)
            results.append(result)
            bank, fname, ep, status, detail, elapsed = result
            ep_short = "UC2" if "Stat" in ep else "UC1"
            status_icon = {"OK": "OK", "WARN": "WARN", "FAIL": "FAIL"}[status]
            print(f"{bank:<22} {fname:<45} {ep_short:<8} {status_icon:<6} {elapsed:>5.1f}s  {detail}")

    # Summary
    print("\n" + "=" * 80)
    ok = sum(1 for r in results if r[3] == "OK")
    warn = sum(1 for r in results if r[3] == "WARN")
    fail = sum(1 for r in results if r[3] == "FAIL")
    total_time = sum(r[5] for r in results)
    print(f"TOTAL: {len(results)} PDFs | OK: {ok} | WARN: {warn} | FAIL: {fail} | Time: {total_time:.0f}s")

    if fail > 0:
        print("\nFAILED:")
        for r in results:
            if r[3] == "FAIL":
                print(f"  {r[0]}/{r[1]}: {r[4]}")

    if warn > 0:
        print("\nWARNINGS:")
        for r in results:
            if r[3] == "WARN":
                print(f"  {r[0]}/{r[1]}: {r[4]}")


if __name__ == "__main__":
    asyncio.run(main())
