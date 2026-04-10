#!/usr/bin/env python3
"""
Compare V2 extraction results against ground truth example JSONs.

Maps each PDF to its expected output from the example files, extracts via API,
then compares key fields and reports mismatches.
"""

import asyncio
import json
import os
import sys
import time

import httpx

BASE = "http://localhost:8001"
AUTH_HEADERS = {"Authorization": "Bearer dydon-ocr-secret-2024"}

# ── UC1 mappings: (pdf_path, example_json, example_key) ──
UC1_TESTS = [
    # Alpha Rheintal 2024
    ("DemoDocuments/Alpha Rheintal 2024/Buy Bond.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Buy Bond"),
    ("DemoDocuments/Alpha Rheintal 2024/Buy ETF.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Buy ETF"),
    ("DemoDocuments/Alpha Rheintal 2024/Buy Gold.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Buy Gold"),
    ("DemoDocuments/Alpha Rheintal 2024/Dividend.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Dividend"),
    ("DemoDocuments/Alpha Rheintal 2024/Dividend2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Dividend2"),
    ("DemoDocuments/Alpha Rheintal 2024/Interest.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Interest"),
    ("DemoDocuments/Alpha Rheintal 2024/Interest Bond.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Interest Bond"),
    ("DemoDocuments/Alpha Rheintal 2024/Sell ETF.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Sell ETF"),
    ("DemoDocuments/Alpha Rheintal 2024/Sell ETF2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Sell ETF2"),
    ("DemoDocuments/Alpha Rheintal 2024/Sell Shares.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/alpha-rheintal-2024.json", "Sell Shares"),
    # Bank Frick (keys include number suffix)
    ("DemoDocuments/Bank Frick/Buy Bonds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Buy Bonds 1"),
    ("DemoDocuments/Bank Frick/Buy ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Buy ETF 1"),
    ("DemoDocuments/Bank Frick/Dividend 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Dividend 1"),
    ("DemoDocuments/Bank Frick/Dividend 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Dividend 2"),
    ("DemoDocuments/Bank Frick/Interest 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Interest 1"),
    ("DemoDocuments/Bank Frick/Interest 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Interest 2"),
    ("DemoDocuments/Bank Frick/Sell -redemption - Bonds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell -redemption - Bonds 1"),
    ("DemoDocuments/Bank Frick/Sell Bond 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell Bond 1"),
    ("DemoDocuments/Bank Frick/Sell ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell ETF 1"),
    ("DemoDocuments/Bank Frick/Sell ETF 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell ETF 2"),
    # Julius Baer (keys include number suffix)
    ("DemoDocuments/Julius Bär/Buy Bonds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Buy Bonds 1"),
    ("DemoDocuments/Julius Bär/Buy Funds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Buy Funds 1"),
    ("DemoDocuments/Julius Bär/Buy Funds 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Buy Funds 2"),
    ("DemoDocuments/Julius Bär/Dividend 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Dividend 1"),
    ("DemoDocuments/Julius Bär/Fee 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Fee 1"),
    ("DemoDocuments/Julius Bär/Interest 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Interest 1"),
    ("DemoDocuments/Julius Bär/Interest 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Interest 2"),
    ("DemoDocuments/Julius Bär/Sell Bonds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Sell Bonds 1"),
    ("DemoDocuments/Julius Bär/Sell ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Sell ETF 1"),
    ("DemoDocuments/Julius Bär/Sell Shares 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/julius-baer.json", "Sell Shares 1"),
    # LGT (note: "Divdend ETF 1" typo in example JSON)
    ("DemoDocuments/LGT/Buy ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Buy ETF 1"),
    ("DemoDocuments/LGT/Buy ETF 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Buy ETF 2"),
    ("DemoDocuments/LGT/Buy ETF 3.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Buy ETF 3"),
    ("DemoDocuments/LGT/Dividend ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Divdend ETF 1"),
    ("DemoDocuments/LGT/Dividend ETF 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Dividend ETF 2"),
    ("DemoDocuments/LGT/Dividend Shares 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Dividend Shares 1"),
    ("DemoDocuments/LGT/Sell ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Sell ETF 1"),
    ("DemoDocuments/LGT/Sell ETF 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Sell ETF 2"),
    ("DemoDocuments/LGT/Sell Fund 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Sell Fund 1"),
    ("DemoDocuments/LGT/Sell Shares 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/lgt.json", "Sell Shares 1"),
]

# ── UC2 mappings: (pdf_path, example_json) ──
UC2_TESTS = [
    ("DemoDocuments/Alpha Rheintal 2024/Kontauszug - keine Transaktion - nur Statement.PDF",
     "DemoDocuments/Supporting Documents/Use case 2/Examples/Alpha_Kontoauszug - keine Transaktion - nur Statement.json"),
    ("DemoDocuments/Alpha Rheintal 2024/Vermögensaufstellung - keine Transaktion - nur Statement.PDF",
     "DemoDocuments/Supporting Documents/Use case 2/Examples/Alpha_Vermögensaufstellung - keine Transaktion - nur Statement.json"),
    ("DemoDocuments/Rahn und Bodmer/Kontauszug - keine Transaktion - nur Statement.PDF",
     "DemoDocuments/Supporting Documents/Use case 2/Examples/Bodmer_Kontoauszug - keine Transaktion - nur Statement.json"),
    ("DemoDocuments/Rahn und Bodmer/Vermögensaufstellung - keine Transaktion - nur Statement.PDF",
     "DemoDocuments/Supporting Documents/Use case 2/Examples/Bodmer_Vermögensaufstellung - keine Transaktion - nur Statement.json"),
]


def load_expected_uc1(json_path: str, key: str) -> dict:
    """Load expected JSON and return the transaction dict for the given key."""
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if key not in data:
        # Try fuzzy match
        for k in data:
            if k.lower().replace(" ", "") == key.lower().replace(" ", ""):
                return data[k]
        raise KeyError(f"Key '{key}' not found in {json_path}. Available: {list(data.keys())}")
    return data[key]


def load_expected_uc2(json_path: str) -> dict:
    """Load expected UC2 JSON (non-standard format with comments, missing commas, flat Items)."""
    import re
    with open(json_path, "r", encoding="utf-8") as f:
        raw = f.read()
    # Strip JS-style comments
    raw = re.sub(r'//.*?$', '', raw, flags=re.MULTILINE)
    # The format has Items as: "Items": [ "key": "val" ... ] (flat, not array of objects)
    # We need to convert this to proper JSON: "Items": [{ "key": "val", ... }]
    # Strategy: replace `[ "key":` with `[{ "key":` and `]` at end of Items with `}]`
    raw = raw.strip()

    # Fix Items block: wrap content in {} to make it an array of one object
    raw = re.sub(r'"Items"\s*:\s*\[', '"Items": [{', raw)
    # Replace the closing ] of Items (last ] before })
    # Find the last ] } pattern and replace ] with }]
    raw = re.sub(r'\]\s*\}', '}]\n}', raw)

    # Add commas between lines that need them
    lines = raw.split('\n')
    fixed = []
    for i, line in enumerate(lines):
        stripped = line.rstrip()
        if stripped and not stripped.endswith(('{', '[', ',', '}', ']', '{,')) and i + 1 < len(lines):
            next_stripped = lines[i + 1].strip()
            if next_stripped and not next_stripped.startswith(('}', ']', '}')):
                stripped += ','
        fixed.append(stripped)
    result = '\n'.join(fixed)

    try:
        return json.loads(result)
    except json.JSONDecodeError as e:
        print(f"  WARNING: Could not parse {json_path}: {e}")
        # Debug: print the fixed JSON
        for i, line in enumerate(result.split('\n'), 1):
            print(f"    {i:3d}: {line}")
        return None


def compare_uc1(actual_txn: dict, expected: dict, label: str) -> list[str]:
    """Compare a single transaction against expected. Returns list of mismatches."""
    mismatches = []

    # Top-level fields
    for field in ["StandardizedCode", "BookDate", "ValueDate", "PortfolioNumber", "Reference"]:
        exp_val = expected.get(field)
        act_val = actual_txn.get(field)
        if exp_val is not None and act_val != exp_val:
            # Normalize for comparison
            if str(act_val).strip() != str(exp_val).strip():
                mismatches.append(f"{field}: got '{act_val}' expected '{exp_val}'")

    # TradeDate (can be null)
    exp_trade = expected.get("TradeDate")
    act_trade = actual_txn.get("TradeDate")
    if exp_trade is None and act_trade is not None:
        mismatches.append(f"TradeDate: got '{act_trade}' expected null")
    elif exp_trade is not None and act_trade != exp_trade:
        mismatches.append(f"TradeDate: got '{act_trade}' expected '{exp_trade}'")

    # Number of movements
    exp_movs = expected.get("Movements", [])
    act_movs = actual_txn.get("Movements", [])
    if len(act_movs) != len(exp_movs):
        mismatches.append(f"Movements count: got {len(act_movs)} expected {len(exp_movs)}")

    # Check amounts in movements
    for i, (act_m, exp_m) in enumerate(zip(act_movs, exp_movs)):
        exp_amounts = exp_m.get("Amounts", [])
        act_amounts = act_m.get("Amounts", [])
        if len(act_amounts) != len(exp_amounts):
            mismatches.append(f"Mov[{i}] amounts count: got {len(act_amounts)} expected {len(exp_amounts)}")

        # Check instrument references (ISIN, Valor)
        exp_refs = {r["Key"]: r["Value"] for r in exp_m.get("Instrument", {}).get("References", [])}
        act_refs = {r["Key"]: r["Value"] for r in act_m.get("Instrument", {}).get("References", [])}
        for ref_key in ["ISIN", "Valor"]:
            if ref_key in exp_refs and exp_refs[ref_key] != act_refs.get(ref_key):
                mismatches.append(f"Mov[{i}] {ref_key}: got '{act_refs.get(ref_key)}' expected '{exp_refs[ref_key]}'")

        # Check key amounts by StandardizedCode
        exp_amt_map = {a["StandardizedCode"]: a["Quantity"] for a in exp_amounts}
        act_amt_map = {a["StandardizedCode"]: a["Quantity"] for a in act_amounts}
        for std_code, exp_qty in exp_amt_map.items():
            act_qty = act_amt_map.get(std_code)
            if act_qty is not None and abs(float(act_qty) - float(exp_qty)) > 0.01:
                mismatches.append(f"Mov[{i}] {std_code} qty: got {act_qty} expected {exp_qty}")

    # SubjectInstrument
    exp_si = expected.get("SubjectInstrument")
    act_si = actual_txn.get("SubjectInstrument")
    if exp_si is not None and act_si is None:
        mismatches.append("SubjectInstrument: missing (expected present)")
    elif exp_si is None and act_si is not None:
        mismatches.append("SubjectInstrument: present (expected null)")

    return mismatches


def compare_uc2(actual_stmt: dict, expected: dict, label: str) -> list[str]:
    """Compare statement extraction against expected."""
    mismatches = []

    for field in ["Bankname", "BankIdentifiyer"]:
        exp = expected.get(field, "")
        act = actual_stmt.get(field, "")
        if exp and act and str(act).strip().lower() != str(exp).strip().lower():
            mismatches.append(f"{field}: got '{act}' expected '{exp}'")

    exp_items = expected.get("Items", [])
    act_items = actual_stmt.get("Items", [])

    if isinstance(exp_items, dict):
        exp_items = [exp_items]
    if isinstance(act_items, dict):
        act_items = [act_items]

    if not act_items:
        mismatches.append("Items: empty")
        return mismatches

    act_it = act_items[0]
    exp_it = exp_items[0] if exp_items else {}

    for field in ["customerName", "bookDate", "documenttyp", "languageCodeISO", "iban", "portfolioNo", "accountNo"]:
        exp_val = exp_it.get(field, "")
        act_val = act_it.get(field, "")
        if exp_val and act_val:
            if str(act_val).strip().lower() != str(exp_val).strip().lower():
                mismatches.append(f"Items[0].{field}: got '{act_val}' expected '{exp_val}'")

    return mismatches


async def run_uc1_test(client: httpx.AsyncClient, pdf_path: str, json_path: str, key: str):
    """Run a single UC1 comparison test."""
    label = f"{os.path.basename(os.path.dirname(pdf_path))}/{key}"

    try:
        expected = load_expected_uc1(json_path, key)
    except (KeyError, FileNotFoundError) as e:
        return (label, "SKIP", str(e), 0.0)

    try:
        with open(pdf_path, "rb") as f:
            pdf_bytes = f.read()

        start = time.time()
        resp = await client.post(
            f"{BASE}/extract",
            headers=AUTH_HEADERS,
            files={"file": (os.path.basename(pdf_path), pdf_bytes, "application/pdf")},
            data={"document_type": "Process", "debug": "false"},
        )
        elapsed = time.time() - start

        if resp.status_code != 200:
            return (label, "FAIL", f"HTTP {resp.status_code}", elapsed)

        data = resp.json()
        txns = data.get("transactions", [])
        if not txns:
            return (label, "FAIL", "0 transactions", elapsed)

        mismatches = compare_uc1(txns[0], expected, label)
        if mismatches:
            return (label, "MISMATCH", mismatches, elapsed)
        return (label, "MATCH", "All fields match", elapsed)

    except httpx.TimeoutException:
        return (label, "FAIL", "TIMEOUT", 300.0)
    except Exception as e:
        return (label, "FAIL", str(e)[:100], 0.0)


async def run_uc2_test(client: httpx.AsyncClient, pdf_path: str, json_path: str):
    """Run a single UC2 comparison test."""
    label = os.path.basename(pdf_path)

    expected = load_expected_uc2(json_path)
    if expected is None:
        return (label, "SKIP", "Could not parse expected JSON", 0.0)

    try:
        with open(pdf_path, "rb") as f:
            pdf_bytes = f.read()

        start = time.time()
        resp = await client.post(
            f"{BASE}/extract",
            headers=AUTH_HEADERS,
            files={"file": (os.path.basename(pdf_path), pdf_bytes, "application/pdf")},
            data={"document_type": "Stat", "debug": "false"},
        )
        elapsed = time.time() - start

        if resp.status_code != 200:
            return (label, "FAIL", f"HTTP {resp.status_code}", elapsed)

        data = resp.json()
        stmt = data.get("statement", {})
        mismatches = compare_uc2(stmt, expected, label)
        if mismatches:
            return (label, "MISMATCH", mismatches, elapsed)
        return (label, "MATCH", "All fields match", elapsed)

    except httpx.TimeoutException:
        return (label, "FAIL", "TIMEOUT", 300.0)
    except Exception as e:
        return (label, "FAIL", str(e)[:100], 0.0)


async def main():
    print("=" * 100)
    print("V2 COMPARISON TEST — Extraction vs Ground Truth Examples")
    print("=" * 100)

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=300.0, write=10.0, pool=10.0)
    ) as client:

        # UC1 Tests
        print(f"\n{'='*60}")
        print(f"UC1 — Transaction Extraction ({len(UC1_TESTS)} tests)")
        print(f"{'='*60}\n")

        uc1_results = []
        for pdf, json_path, key in UC1_TESTS:
            result = await run_uc1_test(client, pdf, json_path, key)
            uc1_results.append(result)
            label, status, detail, elapsed = result

            if status == "MATCH":
                print(f"  MATCH    {label:<50} ({elapsed:.0f}s)")
            elif status == "MISMATCH":
                print(f"  MISMATCH {label:<50} ({elapsed:.0f}s)")
                for m in detail:
                    print(f"           -> {m}")
            elif status == "SKIP":
                print(f"  SKIP     {label:<50} ({detail})")
            else:
                print(f"  FAIL     {label:<50} ({detail})")

        # UC2 Tests
        print(f"\n{'='*60}")
        print(f"UC2 — Statement Extraction ({len(UC2_TESTS)} tests)")
        print(f"{'='*60}\n")

        uc2_results = []
        for pdf, json_path in UC2_TESTS:
            result = await run_uc2_test(client, pdf, json_path)
            uc2_results.append(result)
            label, status, detail, elapsed = result

            if status == "MATCH":
                print(f"  MATCH    {label:<50} ({elapsed:.0f}s)")
            elif status == "MISMATCH":
                print(f"  MISMATCH {label:<50} ({elapsed:.0f}s)")
                for m in detail:
                    print(f"           -> {m}")
            elif status == "SKIP":
                print(f"  SKIP     {label:<50} ({detail})")
            else:
                print(f"  FAIL     {label:<50} ({detail})")

        # Summary
        all_results = uc1_results + uc2_results
        match = sum(1 for r in all_results if r[1] == "MATCH")
        mismatch = sum(1 for r in all_results if r[1] == "MISMATCH")
        fail = sum(1 for r in all_results if r[1] == "FAIL")
        skip = sum(1 for r in all_results if r[1] == "SKIP")
        total_time = sum(r[3] for r in all_results)

        print(f"\n{'='*100}")
        print(f"SUMMARY: {len(all_results)} tests | MATCH: {match} | MISMATCH: {mismatch} | FAIL: {fail} | SKIP: {skip} | Time: {total_time:.0f}s")
        print(f"{'='*100}")


if __name__ == "__main__":
    asyncio.run(main())
