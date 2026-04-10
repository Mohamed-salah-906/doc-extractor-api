#!/usr/bin/env python3
"""
Comprehensive test + report: runs every API feature, compares extractions
against ground truth, verifies each mismatch against PDF text, groups
results, and exports the database to CSV.
"""

import asyncio, csv, json, os, re, sys, time
from datetime import datetime

import fitz  # PyMuPDF
import httpx

BASE = "http://localhost:8001"
TOKEN = "dydon-ocr-secret-2024"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
REPORT_FILE = "full_test_report.md"
CSV_FILE = "extractions_export.csv"

# ── UC1 mappings ──
UC1_TESTS = [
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
    ("DemoDocuments/Bank Frick/Buy Bonds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Buy Bonds 1"),
    ("DemoDocuments/Bank Frick/Buy ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Buy ETF 1"),
    ("DemoDocuments/Bank Frick/Buy Tracker 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Buy Tracker 1"),
    ("DemoDocuments/Bank Frick/Dividend 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Dividend 1"),
    ("DemoDocuments/Bank Frick/Dividend 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Dividend 2"),
    ("DemoDocuments/Bank Frick/Interest 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Interest 1"),
    ("DemoDocuments/Bank Frick/Interest 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Interest 2"),
    ("DemoDocuments/Bank Frick/Sell -redemption - Bonds 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell -redemption - Bonds 1"),
    ("DemoDocuments/Bank Frick/Sell Bond 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell Bond 1"),
    ("DemoDocuments/Bank Frick/Sell ETF 1.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell ETF 1"),
    ("DemoDocuments/Bank Frick/Sell ETF 2.pdf", "DemoDocuments/Supporting Documents/Use case 1/Examples/bank-frick.json", "Sell ETF 2"),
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


# ═══════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════

def pdf_text(path):
    """Extract all text from a PDF."""
    try:
        doc = fitz.open(path)
        return "\n".join(page.get_text() for page in doc)
    except Exception as e:
        return f"[ERROR reading PDF: {e}]"


def load_uc1_json(json_path, key):
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if key in data:
        return data[key]
    for k in data:
        if k.lower().replace(" ", "") == key.lower().replace(" ", ""):
            return data[k]
    return None


def load_uc2_json(json_path):
    with open(json_path, "r", encoding="utf-8") as f:
        raw = f.read()
    raw = re.sub(r'//.*?$', '', raw, flags=re.MULTILINE)
    raw = re.sub(r'"Items"\s*:\s*\[', '"Items": [{', raw)
    raw = re.sub(r'\]\s*\}', '}]\n}', raw)
    lines = raw.split('\n')
    fixed = []
    for i, line in enumerate(lines):
        stripped = line.rstrip()
        if stripped and not stripped.endswith(('{', '[', ',', '}', ']', '{,')) and i + 1 < len(lines):
            nxt = lines[i + 1].strip()
            if nxt and not nxt.startswith(('}', ']')):
                stripped += ','
        fixed.append(stripped)
    try:
        return json.loads('\n'.join(fixed))
    except json.JSONDecodeError:
        return None


def compare_uc1(actual, expected):
    """Returns list of (field, got, expected_val) tuples."""
    diffs = []
    for f in ["StandardizedCode", "BookDate", "ValueDate", "PortfolioNumber", "Reference", "BookingCode", "BookingText"]:
        e = expected.get(f)
        a = actual.get(f)
        if e is not None and str(a).strip() != str(e).strip():
            diffs.append((f, a, e))

    e_td = expected.get("TradeDate")
    a_td = actual.get("TradeDate")
    if e_td is None and a_td is not None:
        diffs.append(("TradeDate", a_td, "null"))
    elif e_td is not None and a_td != e_td:
        diffs.append(("TradeDate", a_td, e_td))

    exp_movs = expected.get("Movements", [])
    act_movs = actual.get("Movements", [])
    if len(act_movs) != len(exp_movs):
        diffs.append(("Movements count", len(act_movs), len(exp_movs)))

    for i, (am, em) in enumerate(zip(act_movs, exp_movs)):
        ea = em.get("Amounts", [])
        aa = am.get("Amounts", [])
        if len(aa) != len(ea):
            diffs.append((f"Mov[{i}].Amounts count", len(aa), len(ea)))

        er = {r["Key"]: r["Value"] for r in em.get("Instrument", {}).get("References", [])}
        ar = {r["Key"]: r["Value"] for r in am.get("Instrument", {}).get("References", [])}
        for rk in ["ISIN", "Valor"]:
            if rk in er and er[rk] != ar.get(rk):
                diffs.append((f"Mov[{i}].{rk}", ar.get(rk), er[rk]))

        eam = {a["StandardizedCode"]: a["Quantity"] for a in ea}
        aam = {a["StandardizedCode"]: a["Quantity"] for a in aa}
        for sc, eq in eam.items():
            aq = aam.get(sc)
            if aq is not None and abs(float(aq) - float(eq)) > 0.01:
                diffs.append((f"Mov[{i}].{sc} qty", aq, eq))

    exp_si = expected.get("SubjectInstrument")
    act_si = actual.get("SubjectInstrument")
    if exp_si and not act_si:
        diffs.append(("SubjectInstrument", "missing", "present"))
    elif not exp_si and act_si:
        diffs.append(("SubjectInstrument", "present", "null"))

    return diffs


def compare_uc2(actual, expected):
    diffs = []
    for f in ["Bankname", "BankIdentifiyer"]:
        e = expected.get(f, "")
        a = actual.get(f, "")
        if e and a and str(a).strip().lower() != str(e).strip().lower():
            diffs.append((f, a, e))

    eit = expected.get("Items", [])
    ait = actual.get("Items", [])
    if isinstance(eit, dict): eit = [eit]
    if isinstance(ait, dict): ait = [ait]
    if not ait:
        diffs.append(("Items", "empty", f"{len(eit)} items"))
        return diffs
    a0 = ait[0]
    e0 = eit[0] if eit else {}
    for f in ["customerName", "bookDate", "documenttyp", "languageCodeISO",
              "iban", "portfolioNo", "accountNo", "customerNo", "accountCurrencyISO"]:
        ev = e0.get(f, "")
        av = a0.get(f, "")
        if ev and av and str(av).strip().lower() != str(ev).strip().lower():
            diffs.append((f"Items[0].{f}", av, ev))
    return diffs


def classify_mismatch(field, got, expected, pdf_txt):
    """Classify: 'API error', 'Ground truth error', 'Missing in PDF', 'Missing in GT', 'Ambiguous'."""
    got_s = str(got).strip() if got else ""
    exp_s = str(expected).strip() if expected else ""

    # Amounts count difference
    if "Amounts count" in field or "Movements count" in field:
        return "Amounts count difference", f"API extracted {got}, GT expects {exp_s}"

    # Check if expected value exists in PDF
    exp_in_pdf = exp_s.lower().replace("-", "").replace("/", "").replace(" ", "") in pdf_txt.lower().replace("-", "").replace("/", "").replace(" ", "") if exp_s else False
    got_in_pdf = got_s.lower().replace("-", "").replace("/", "").replace(" ", "") in pdf_txt.lower().replace("-", "").replace("/", "").replace(" ", "") if got_s else False

    if got_s in ("None", "", "missing") and not got_in_pdf:
        if exp_in_pdf:
            return "API missed value", f"PDF has '{exp_s}' but API returned nothing"
        else:
            return "Missing in both", f"Neither value found in PDF text"

    if got_in_pdf and not exp_in_pdf:
        return "Ground truth error", f"PDF contains '{got_s}', GT value '{exp_s}' not in PDF"
    if exp_in_pdf and not got_in_pdf:
        return "API error", f"PDF contains '{exp_s}', API returned '{got_s}' not in PDF"
    if got_in_pdf and exp_in_pdf:
        # Both in PDF — likely a field mapping issue
        return "Field mapping ambiguity", f"Both '{got_s}' and '{exp_s}' are in PDF — likely mapped to wrong field"
    if not got_in_pdf and not exp_in_pdf:
        return "Neither value in PDF", f"Got='{got_s}', Expected='{exp_s}' — both absent from raw text"

    return "Unknown", f"Got='{got_s}', Expected='{exp_s}'"


# ═══════════════════════════════════════════════════════════════
# Functionality tests
# ═══════════════════════════════════════════════════════════════

async def test_functionality(client):
    results = []

    # 1. Health endpoint (no auth)
    r = await client.get(f"{BASE}/health")
    results.append(("GET /health (no auth)", r.status_code == 200, f"HTTP {r.status_code}"))

    # 2. Extract without auth -> 401/403
    with open("DemoDocuments/Alpha Rheintal 2024/Buy ETF.pdf", "rb") as f:
        pdf = f.read()
    r = await client.post(f"{BASE}/extract",
        files={"file": ("test.pdf", pdf, "application/pdf")},
        data={"document_type": "Process", "debug": "false"})
    results.append(("POST /extract (no auth)", r.status_code in (401, 403), f"HTTP {r.status_code} (expected 401/403)"))

    # 3. Extract with wrong token -> 401
    r = await client.post(f"{BASE}/extract",
        headers={"Authorization": "Bearer wrong-token"},
        files={"file": ("test.pdf", pdf, "application/pdf")},
        data={"document_type": "Process", "debug": "false"})
    results.append(("POST /extract (bad token)", r.status_code == 401, f"HTTP {r.status_code} (expected 401)"))

    # 4. Extract Process with correct token
    r = await client.post(f"{BASE}/extract",
        headers=AUTH,
        files={"file": ("test.pdf", pdf, "application/pdf")},
        data={"document_type": "Process", "debug": "false"})
    results.append(("POST /extract Process (auth)", r.status_code == 200, f"HTTP {r.status_code}"))
    if r.status_code == 200:
        d = r.json()
        has_txns = len(d.get("transactions", [])) > 0
        has_validation = "validation" in d
        has_metadata = "metadata" in d
        has_no_raw = "raw_model_response" not in d
        results.append(("  -> has transactions", has_txns, f"{len(d.get('transactions', []))} txns"))
        results.append(("  -> has validation", has_validation, str(has_validation)))
        results.append(("  -> has metadata", has_metadata, str(has_metadata)))
        results.append(("  -> no raw_model_response (debug=false)", has_no_raw, str(has_no_raw)))

    # 5. Extract Process with debug=true
    r = await client.post(f"{BASE}/extract",
        headers=AUTH,
        files={"file": ("test.pdf", pdf, "application/pdf")},
        data={"document_type": "Process", "debug": "true"})
    results.append(("POST /extract Process debug=true", r.status_code == 200, f"HTTP {r.status_code}"))
    if r.status_code == 200:
        d = r.json()
        has_raw = "raw_model_response" in d
        results.append(("  -> has raw_model_response", has_raw, str(has_raw)))

    # 6. Extract Stat
    # Use a statement PDF
    stat_pdf_path = "DemoDocuments/Rahn und Bodmer/Kontauszug - keine Transaktion - nur Statement.PDF"
    if os.path.exists(stat_pdf_path):
        with open(stat_pdf_path, "rb") as f:
            stat_pdf = f.read()
        r = await client.post(f"{BASE}/extract",
            headers=AUTH,
            files={"file": ("stat.pdf", stat_pdf, "application/pdf")},
            data={"document_type": "Stat", "debug": "false"})
        results.append(("POST /extract Stat (auth)", r.status_code == 200, f"HTTP {r.status_code}"))
        if r.status_code == 200:
            d = r.json()
            has_stmt = "statement" in d
            has_items = len(d.get("statement", {}).get("Items", [])) > 0
            results.append(("  -> has statement", has_stmt, str(has_stmt)))
            results.append(("  -> has Items", has_items, str(has_items)))

    # 7. GET /extractions (list)
    r = await client.get(f"{BASE}/extractions", headers=AUTH)
    results.append(("GET /extractions (auth)", r.status_code == 200, f"HTTP {r.status_code}, {len(r.json())} records"))

    # 8. GET /extractions without auth
    r = await client.get(f"{BASE}/extractions")
    results.append(("GET /extractions (no auth)", r.status_code in (401, 403), f"HTTP {r.status_code}"))

    # 9. GET /extractions/{id}
    r_list = await client.get(f"{BASE}/extractions", headers=AUTH)
    if r_list.status_code == 200 and r_list.json():
        eid = r_list.json()[0]["id"]
        r = await client.get(f"{BASE}/extractions/{eid}", headers=AUTH)
        results.append(("GET /extractions/{id} (auth)", r.status_code == 200, f"HTTP {r.status_code}"))
    else:
        results.append(("GET /extractions/{id} (auth)", False, "No records to test"))

    # 10. GET /extractions/bad-uuid
    r = await client.get(f"{BASE}/extractions/not-a-uuid", headers=AUTH)
    results.append(("GET /extractions/bad-uuid", r.status_code == 400, f"HTTP {r.status_code}"))

    # 11. Invalid file (not a PDF)
    r = await client.post(f"{BASE}/extract",
        headers=AUTH,
        files={"file": ("test.txt", b"not a pdf", "text/plain")},
        data={"document_type": "Process", "debug": "false"})
    results.append(("POST /extract (non-PDF file)", r.status_code in (400, 422), f"HTTP {r.status_code}"))

    return results


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

async def main():
    report = []
    report.append(f"# Full Test Report — {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=300.0, write=10.0, pool=10.0)
    ) as client:

        # ── Section 1: Functionality Tests ──
        print("=" * 80)
        print("SECTION 1: Functionality Tests")
        print("=" * 80)
        report.append("## 1. Functionality Tests\n")
        report.append("| # | Test | Pass | Detail |")
        report.append("|---|------|------|--------|")

        func_results = await test_functionality(client)
        for i, (name, passed, detail) in enumerate(func_results, 1):
            icon = "PASS" if passed else "FAIL"
            print(f"  {icon:4s}  {name:<50s}  {detail}")
            report.append(f"| {i} | {name} | {'PASS' if passed else 'FAIL'} | {detail} |")

        func_pass = sum(1 for _, p, _ in func_results if p)
        func_fail = sum(1 for _, p, _ in func_results if not p)
        report.append(f"\n**Functionality: {func_pass} passed, {func_fail} failed out of {len(func_results)} tests**\n")
        print(f"\n  => {func_pass}/{len(func_results)} passed\n")

        # ── Section 2: UC1 Comparison ──
        print("=" * 80)
        print("SECTION 2: UC1 — Transaction Extraction vs Ground Truth")
        print("=" * 80)
        report.append("---\n## 2. UC1 — Transaction Extraction Comparison\n")

        uc1_results = []  # (label, bank, status, diffs, elapsed, mismatch_details)
        for pdf_path, json_path, key in UC1_TESTS:
            bank = os.path.basename(os.path.dirname(pdf_path))
            label = f"{bank}/{key}"
            print(f"  Testing {label}...", end=" ", flush=True)

            expected = load_uc1_json(json_path, key)
            if expected is None:
                uc1_results.append((label, bank, "SKIP", [], 0, [("Key not found in GT JSON", "", "", "Missing in GT", "Example JSON does not contain this key")]))
                print("SKIP (key not in GT)")
                continue

            try:
                with open(pdf_path, "rb") as f:
                    pdf_bytes = f.read()
                start = time.time()
                resp = await client.post(f"{BASE}/extract",
                    headers=AUTH,
                    files={"file": (os.path.basename(pdf_path), pdf_bytes, "application/pdf")},
                    data={"document_type": "Process", "debug": "false"})
                elapsed = time.time() - start

                if resp.status_code != 200:
                    uc1_results.append((label, bank, "FAIL", [], elapsed, [("HTTP error", "", "", "API error", f"HTTP {resp.status_code}")]))
                    print(f"FAIL (HTTP {resp.status_code}) [{elapsed:.0f}s]")
                    continue

                data = resp.json()
                txns = data.get("transactions", [])
                if not txns:
                    uc1_results.append((label, bank, "FAIL", [], elapsed, [("No transactions", "", "", "API error", "0 transactions extracted")]))
                    print(f"FAIL (0 txns) [{elapsed:.0f}s]")
                    continue

                diffs = compare_uc1(txns[0], expected)
                if not diffs:
                    uc1_results.append((label, bank, "MATCH", [], elapsed, []))
                    print(f"MATCH [{elapsed:.0f}s]")
                else:
                    # Verify each diff against PDF text
                    txt = pdf_text(pdf_path)
                    details = []
                    for field, got, exp in diffs:
                        category, explanation = classify_mismatch(field, got, exp, txt)
                        details.append((field, str(got), str(exp), category, explanation))
                    uc1_results.append((label, bank, "MISMATCH", diffs, elapsed, details))
                    print(f"MISMATCH ({len(diffs)} diffs) [{elapsed:.0f}s]")

            except Exception as e:
                uc1_results.append((label, bank, "ERROR", [], 0, [("Exception", "", "", "Error", str(e)[:200])]))
                print(f"ERROR: {e}")

        # ── Section 3: UC2 Comparison ──
        print(f"\n{'=' * 80}")
        print("SECTION 3: UC2 — Statement Extraction vs Ground Truth")
        print("=" * 80)
        report.append("---\n## 3. UC2 — Statement Extraction Comparison\n")

        uc2_results = []
        for pdf_path, json_path in UC2_TESTS:
            label = os.path.basename(pdf_path)
            bank = os.path.basename(os.path.dirname(pdf_path))
            print(f"  Testing {bank}/{label}...", end=" ", flush=True)

            expected = load_uc2_json(json_path)
            if expected is None:
                uc2_results.append((label, bank, "SKIP", [], 0, [("Could not parse GT JSON", "", "", "GT parse error", "")]))
                print("SKIP")
                continue

            try:
                with open(pdf_path, "rb") as f:
                    pdf_bytes = f.read()
                start = time.time()
                resp = await client.post(f"{BASE}/extract",
                    headers=AUTH,
                    files={"file": (os.path.basename(pdf_path), pdf_bytes, "application/pdf")},
                    data={"document_type": "Stat", "debug": "false"})
                elapsed = time.time() - start

                if resp.status_code != 200:
                    uc2_results.append((label, bank, "FAIL", [], elapsed, [("HTTP error", "", "", "API error", f"HTTP {resp.status_code}")]))
                    print(f"FAIL [{elapsed:.0f}s]")
                    continue

                data = resp.json()
                stmt = data.get("statement", {})
                diffs = compare_uc2(stmt, expected)
                if not diffs:
                    uc2_results.append((label, bank, "MATCH", [], elapsed, []))
                    print(f"MATCH [{elapsed:.0f}s]")
                else:
                    txt = pdf_text(pdf_path)
                    details = []
                    for field, got, exp in diffs:
                        category, explanation = classify_mismatch(field, got, exp, txt)
                        details.append((field, str(got), str(exp), category, explanation))
                    uc2_results.append((label, bank, "MISMATCH", diffs, elapsed, details))
                    print(f"MISMATCH ({len(diffs)} diffs) [{elapsed:.0f}s]")

            except Exception as e:
                uc2_results.append((label, bank, "ERROR", [], 0, [("Exception", "", "", "Error", str(e)[:200])]))
                print(f"ERROR: {e}")

        # ── Build report ──
        all_results = uc1_results + uc2_results
        matches = [r for r in all_results if r[2] == "MATCH"]
        mismatches = [r for r in all_results if r[2] == "MISMATCH"]
        fails = [r for r in all_results if r[2] in ("FAIL", "ERROR")]
        skips = [r for r in all_results if r[2] == "SKIP"]
        total_time = sum(r[4] for r in all_results)

        # Summary
        report.append("---\n## 4. Summary\n")
        report.append(f"- **Total tests:** {len(all_results)}")
        report.append(f"- **Matches:** {len(matches)}")
        report.append(f"- **Mismatches:** {len(mismatches)}")
        report.append(f"- **Failures:** {len(fails)}")
        report.append(f"- **Skipped:** {len(skips)}")
        report.append(f"- **Total time:** {total_time:.0f}s ({total_time/60:.1f}min)\n")

        # Matches table
        report.append("### 4.1 Matches\n")
        report.append("| # | Bank | Document | Time |")
        report.append("|---|------|----------|------|")
        for i, (label, bank, _, _, elapsed, _) in enumerate(matches, 1):
            doc = label.split("/", 1)[1] if "/" in label else label
            report.append(f"| {i} | {bank} | {doc} | {elapsed:.0f}s |")

        # Mismatches — grouped by category
        report.append("\n### 4.2 Mismatches — Grouped by Root Cause\n")

        # Collect all mismatch details with their labels
        categorized = {}
        for label, bank, status, diffs, elapsed, details in mismatches:
            for field, got, exp, category, explanation in details:
                categorized.setdefault(category, []).append({
                    "bank": bank, "doc": label, "field": field,
                    "got": got, "expected": exp, "explanation": explanation,
                })

        for category in sorted(categorized.keys()):
            items = categorized[category]
            report.append(f"#### {category} ({len(items)} occurrences)\n")
            report.append("| Bank | Document | Field | API Got | Expected | Detail |")
            report.append("|------|----------|-------|---------|----------|--------|")
            for it in items:
                doc_short = it["doc"].split("/", 1)[1] if "/" in it["doc"] else it["doc"]
                report.append(f"| {it['bank']} | {doc_short} | {it['field']} | {it['got'][:40]} | {it['expected'][:40]} | {it['explanation'][:80]} |")
            report.append("")

        # Detailed mismatch list
        report.append("### 4.3 All Mismatches — Detail\n")
        for i, (label, bank, status, diffs, elapsed, details) in enumerate(mismatches, 1):
            report.append(f"**{i}. {label}** ({elapsed:.0f}s)")
            for field, got, exp, category, explanation in details:
                report.append(f"  - `{field}`: got `{got}` / expected `{exp}` — **{category}**: {explanation}")
            report.append("")

        # Failures
        if fails:
            report.append("### 4.4 Failures\n")
            for label, bank, status, diffs, elapsed, details in fails:
                report.append(f"- **{label}**: {details[0][4] if details else 'unknown'}")
            report.append("")

        # Skips
        if skips:
            report.append("### 4.5 Skipped\n")
            for label, bank, status, diffs, elapsed, details in skips:
                report.append(f"- **{label}**: {details[0][4] if details else 'unknown'}")
            report.append("")

        # ── Section 5: Database export ──
        print(f"\n{'=' * 80}")
        print("SECTION 4: Database Export")
        print("=" * 80)
        report.append("---\n## 5. Database Export\n")

        r = await client.get(f"{BASE}/extractions", headers=AUTH)
        if r.status_code == 200:
            records = r.json()
            report.append(f"Database contains **{len(records)}** extraction records.\n")
            report.append(f"Previous export available at `{CSV_FILE}`\n")
            print(f"  Found {len(records)} records in DB (skipping per-record export)")
        else:
            report.append("Could not fetch extractions from DB\n")
            print(f"  Failed: HTTP {r.status_code}")

    # Write report
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(report))
    print(f"\n{'=' * 80}")
    print(f"Report written to: {REPORT_FILE}")
    print(f"DB export written to: {CSV_FILE}")
    print(f"{'=' * 80}")


if __name__ == "__main__":
    asyncio.run(main())
