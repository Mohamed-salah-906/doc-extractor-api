#!/usr/bin/env python3
"""
Bank Document OCR Extractor API — V2 (Rule-Based)

Two endpoints:
  POST /extract/transactions  — extract full transaction data from any bank document
  POST /extract/statement     — extract statement header/metadata from bank statements

Pipeline: PDF validation -> Metadata extraction -> Qwen OCR -> ISO/regex validation -> JSON
"""

import base64
import json
import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from typing import Optional, Union

import fitz  # PyMuPDF
import httpx
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import Extraction, async_session, init_db
from json_logger import setup_logging

# ------------------------------------------------------------------ #
# Logging
# ------------------------------------------------------------------ #
setup_logging()
log = logging.getLogger(__name__)

# ------------------------------------------------------------------ #
# Configuration
# ------------------------------------------------------------------ #
VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "https://nlp-gpu.dydon.net/ollama-api")
VLLM_MODEL = os.getenv("VLLM_MODEL", "qwen3.5-27b")
VLLM_PASSWORD = os.getenv("VLLM_PASSWORD", "9u529Q2$kvL9")
VLLM_MAX_TOKENS = int(os.getenv("VLLM_MAX_TOKENS", "16384"))
VLLM_TEMPERATURE = float(os.getenv("VLLM_TEMPERATURE", "0.1"))
VLLM_MAX_RETRIES = int(os.getenv("VLLM_MAX_RETRIES", "2"))
PDF_DPI = int(os.getenv("PDF_DPI", "200"))

HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}
if VLLM_PASSWORD:
    HEADERS["Authorization"] = f"Bearer {VLLM_PASSWORD}"


# ------------------------------------------------------------------ #
# Pydantic models — UC1 Transaction schema
# ------------------------------------------------------------------ #
class InstrumentReference(BaseModel):
    Key: str
    Value: str


class Instrument(BaseModel):
    Type: str
    Name: str
    QuoteType: Optional[str] = None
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
    TradeDate: Optional[str] = None
    BookDate: str
    ValueDate: str
    ExDate: Optional[str] = None
    Reference: str
    Movements: list[Movement] = []
    SubjectInstrument: Optional[Instrument] = None


# ------------------------------------------------------------------ #
# Pydantic models — UC2 Statement schema
# ------------------------------------------------------------------ #
class StatementItem(BaseModel):
    amount: str = ""
    bookDate: str = ""
    accountNo: str = ""
    accountCurrencyISO: str = ""
    portfolioNo: str = ""
    languageCodeISO: str = ""
    transactionDetails: str = ""
    debitCredit: str = ""
    valueDate: str = ""
    customerNo: str = ""
    iban: str = ""
    customerName: str = ""
    securityISIN: str = ""
    ordernumber: str = ""
    Pages: str = ""
    bankstatementID: str = ""
    documenttyp: str = ""


class StatementResult(BaseModel):
    createdby: str = "DYDON"
    processingdate: str = ""
    Bankname: str = ""
    BankIdentifiyer: str = ""
    Items: list[StatementItem] = []


# ------------------------------------------------------------------ #
# Pydantic models — shared metadata, validation, responses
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


class TransactionExtractionResponse(BaseModel):
    id: Optional[str] = None
    created_at: Optional[str] = None
    metadata: PDFMetadata
    transactions: list[Transaction]
    validation: ValidationReport


class TransactionDebugResponse(BaseModel):
    id: Optional[str] = None
    created_at: Optional[str] = None
    metadata: PDFMetadata
    transactions: list[Transaction]
    validation: ValidationReport
    raw_model_response: str


class StatementExtractionResponse(BaseModel):
    id: Optional[str] = None
    created_at: Optional[str] = None
    metadata: PDFMetadata
    statement: StatementResult
    validation: ValidationReport


class StatementDebugResponse(BaseModel):
    id: Optional[str] = None
    created_at: Optional[str] = None
    metadata: PDFMetadata
    statement: StatementResult
    validation: ValidationReport
    raw_model_response: str


class ExtractionSummary(BaseModel):
    id: str
    filename: str
    created_at: str


# ------------------------------------------------------------------ #
# Constants — allowed StandardizedCodes (from .txt files + examples)
# ------------------------------------------------------------------ #
BOOKING_STANDARDIZED_CODES = {
    # From BookingStandardizedCode.txt (107)
    "Cash Dividend", "Stock Dividend", "Coupon", "SLB Income", "Interest Income",
    "Dividend Reinvestment", "Dividend Option", "Premium Dividend", "Capital Gain",
    "Accumulation", "Buy", "Sell", "Capital Call", "Redemption",
    "Receive against Payment", "Delivery against Payment", "Spot", "Stock Split",
    "Spin-Off", "Capital Increase", "Exchange of Security", "Rights Issue",
    "Pari-Passu", "Execution Of Right", "Bonus Issue", "Variation Margin In",
    "Variation Margin Out", "Capital Distribution", "Management Fee", "Performance Fee",
    "Custody Fee", "Custody Service Fee", "Account Fee",
    "Withholding Tax on Security", "Value Added Tax", "Stamp Duty",
    "Inflow Cash (Internal)", "Outflow Cash (Internal)",
    "Inflow Security (Internal)", "Outflow Security (Internal)",
    "Inflow Cash", "Outflow Cash", "Inflow Security", "Outflow Security",
    "Change in Security", "Booking out of valueless Security", "External Fee",
    "Merger", "Conversion", "Loan", "Loan Reduction", "Deposit", "Deposit Reduction",
    "Loan Delivery", "Deposit Delivery", "Financial Transaction Tax",
    "Decrease in fractional ownership", "Increase in fractional ownership",
    "Mortgage Interest", "Rental Income", "Interest Expense",
    "Interest Expense (Negative Interest)", "All-In Fee", "Account Transfer",
    "Reimbursement", "Cost Correction", "Retrocession", "Forward Opening",
    "Forward Maturity", "Controlling Fee", "Loan Increase", "Loan Decrease",
    "Deposit Increase", "Deposit Decrease", "Take On Cash (positiv)",
    "Take On Cash (negative)", "Take On Security Long", "Take On Security Short",
    "Take On FX Forward", "Take On Loan", "Take On Deposit",
    "Withholding Tax on Cash", "Financial Transaction Tax on Security",
    "Share Premium", "Mortgage Fee", "Inflow Cash Misc.", "Outflow Cash Misc.",
    "Expense on Security", "Option Buy to Open", "Option Buy to Close",
    "Option Sell to Open", "Option Sell to Close", "Option Exercise",
    "Option Assign", "Option Lapse", "Future Buy to Open", "Future Buy to Close",
    "Future Sell to Open", "Future Sell to Close", "Liquidation", "Total Liquidation",
    "Withholding Tax Return", "Payment", "Incoming Payment",
    "Subscription Prepayment", "Early Redemption", "Partial Redemption",
    # Additional codes from examples
    "Dividend", "Fee", "Interest",
}

AMOUNT_STANDARDIZED_CODES = {
    # From AmountStandardizedCode.txt (58)
    "Gross", "Brokerage Fee", "Ticket Fee", "Transfer Fee", "Exchange Fee",
    "Clearing Fee", "External Fees / Expenses", "Tax Retention", "Stamp Duty",
    "VAT", "Withholding tax", "Accrued Interest", "Exercise Fee", "Penalty Fee",
    "Tax Others", "Tax on Profits", "Custody Service", "Local Tax", "Discount",
    "Partial Redemption Withholding Amount", "Cash disbursement", "Fee Discount",
    "Transaction Tax", "Reclaimable Tax", "Capital Gain", "Premium", "Repayment",
    "Reinvestment", "Deal", "Cash Dividend", "Interest", "Premium Dividend",
    "Accumulation", "Misc", "Capital Call", "Redemption",
    "Virtual Foreign Exchange Amount", "Foreign Exchange", "Variation Margin",
    "Management Fee", "Performance Fee", "Management Expenses", "Custody Fee",
    "Cash Receipt", "Cash Withdrawal", "Virtual Money Market Amount", "Mortgage",
    "Rental Income", "All - In Fee", "Backload Fees", "Tax Credit",
    "Fraction In", "Fraction Out", "Commission", "Capital Gains Tax",
    "Payment Fee", "Future Profit", "Future Loss",
    # Additional codes from examples
    "Broker Fee", "Delivery Fee", "Foreign Commission", "Tax",
    "Trading Fee", "Withholding Tax",
}

# ------------------------------------------------------------------ #
# Constants — ISO validation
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
    "SE", "NO", "DK", "RU", "XS", "JE",
}

RE_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_EU_DATE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
RE_CURRENCY = re.compile(r"^[A-Z]{3}$")
RE_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]+$")
RE_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
RE_VALOR = re.compile(r"^\d+$")
RE_DECIMAL_CLEAN = re.compile(r"^-?\d+(\.\d+)?$")


# ------------------------------------------------------------------ #
# UC1 — Transaction system prompt
# ------------------------------------------------------------------ #
TRANSACTION_SYSTEM_PROMPT = """\
You are a financial document OCR extraction system for Swiss and Liechtenstein bank statements.

Given document image(s), extract every financial transaction and return a JSON array.

### JSON Schema

```json
{
  "PortfolioNumber": "<REAL portfolio number exactly as shown in document>",
  "BookingCode": "<original booking type in original language>",
  "StandardizedCode": "<one of the allowed BookingStandardizedCodes below>",
  "BookingText": "<full descriptive text of the transaction>",
  "TradeDate": "YYYY-MM-DD or null",
  "BookDate": "YYYY-MM-DD",
  "ValueDate": "YYYY-MM-DD",
  "ExDate": "YYYY-MM-DD or null",
  "Reference": "<bank reference / order number exactly as shown>",
  "Movements": [
    {
      "Instrument": {
        "Type": "Security",
        "Name": "<instrument name>",
        "QuoteType": "<Percentage|Piece|null>",
        "References": [
          {"Key": "Valor", "Value": "<valor number>"},
          {"Key": "ISIN", "Value": "<ISIN>"},
          {"Key": "SecurityNumber", "Value": "<if present>"},
          {"Key": "Wertpapierkennnummer", "Value": "<if present>"}
        ]
      },
      "NetQuantity": "<positive for buy, negative for sell>",
      "Price": "<price or null if not stated>",
      "PriceCurrency": "<currency or null>",
      "Amounts": []
    },
    {
      "Instrument": {
        "Type": "Account",
        "Name": "Money Account <CCY>",
        "QuoteType": "Piece",
        "References": [
          {"Key": "Number", "Value": "<REAL account number>"},
          {"Key": "IBAN", "Value": "<IBAN if present>"}
        ]
      },
      "NetQuantity": "<net cash amount>",
      "Price": 1,
      "PriceCurrency": "<CCY>",
      "Amounts": [
        {
          "AmountCode": "<original label from document>",
          "StandardizedCode": "<one of the allowed AmountStandardizedCodes below>",
          "Quantity": "<signed amount>",
          "Currency": "<CCY>"
        }
      ]
    }
  ],
  "SubjectInstrument": null
}
```

### Allowed BookingStandardizedCode values

Cash Dividend, Stock Dividend, Coupon, SLB Income, Interest Income, Dividend Reinvestment, Dividend Option, Premium Dividend, Capital Gain, Accumulation, Buy, Sell, Capital Call, Redemption, Receive against Payment, Delivery against Payment, Spot, Stock Split, Spin-Off, Capital Increase, Exchange of Security, Rights Issue, Pari-Passu, Execution Of Right, Bonus Issue, Variation Margin In, Variation Margin Out, Capital Distribution, Management Fee, Performance Fee, Custody Fee, Custody Service Fee, Account Fee, Withholding Tax on Security, Value Added Tax, Stamp Duty, Inflow Cash (Internal), Outflow Cash (Internal), Inflow Security (Internal), Outflow Security (Internal), Inflow Cash, Outflow Cash, Inflow Security, Outflow Security, Change in Security, Booking out of valueless Security, External Fee, Merger, Conversion, Loan, Loan Reduction, Deposit, Deposit Reduction, Loan Delivery, Deposit Delivery, Financial Transaction Tax, Decrease in fractional ownership, Increase in fractional ownership, Mortgage Interest, Rental Income, Interest Expense, Interest Expense (Negative Interest), All-In Fee, Account Transfer, Reimbursement, Cost Correction, Retrocession, Forward Opening, Forward Maturity, Controlling Fee, Loan Increase, Loan Decrease, Deposit Increase, Deposit Decrease, Take On Cash (positiv), Take On Cash (negative), Take On Security Long, Take On Security Short, Take On FX Forward, Take On Loan, Take On Deposit, Withholding Tax on Cash, Financial Transaction Tax on Security, Share Premium, Mortgage Fee, Inflow Cash Misc., Outflow Cash Misc., Expense on Security, Option Buy to Open, Option Buy to Close, Option Sell to Open, Option Sell to Close, Option Exercise, Option Assign, Option Lapse, Future Buy to Open, Future Buy to Close, Future Sell to Open, Future Sell to Close, Liquidation, Total Liquidation, Withholding Tax Return, Payment, Incoming Payment, Subscription Prepayment, Early Redemption, Partial Redemption, Dividend, Fee, Interest, Coupon

### Allowed AmountStandardizedCode values

Gross, Brokerage Fee, Ticket Fee, Transfer Fee, Exchange Fee, Clearing Fee, External Fees / Expenses, Tax Retention, Stamp Duty, VAT, Withholding tax, Accrued Interest, Exercise Fee, Penalty Fee, Tax Others, Tax on Profits, Custody Service, Local Tax, Discount, Partial Redemption Withholding Amount, Cash disbursement, Fee Discount, Transaction Tax, Reclaimable Tax, Capital Gain, Premium, Repayment, Reinvestment, Deal, Cash Dividend, Interest, Premium Dividend, Accumulation, Misc, Capital Call, Redemption, Virtual Foreign Exchange Amount, Foreign Exchange, Variation Margin, Management Fee, Performance Fee, Management Expenses, Custody Fee, Cash Receipt, Cash Withdrawal, Virtual Money Market Amount, Mortgage, Rental Income, All - In Fee, Backload Fees, Tax Credit, Fraction In, Fraction Out, Commission, Capital Gains Tax, Payment Fee, Future Profit, Future Loss, Broker Fee, Delivery Fee, Foreign Commission, Tax, Trading Fee, Withholding Tax

### Rules

1. Extract the REAL portfolio number exactly as shown (e.g. "80 1.859.305.04", "0103368/000", "0227.2029 02.01"). Do NOT mask or replace it.
2. Extract the REAL account number exactly as shown (e.g. "16 1.859.239.02", "0103368/001.000.840"). Do NOT mask.
3. If the account has an IBAN, include it as a separate Reference with Key="IBAN".
4. BookingCode: preserve the original language exactly as it appears in the document (German or English).
5. StandardizedCode: map to one of the allowed BookingStandardizedCodes above. For interest/coupon payments:
   - Use "Coupon" when the document language is German (e.g. BookingCode "Zinsgutschrift", "Coupons-Zinszahlung").
   - Use "Interest" when the document language is English (e.g. BookingCode "Interest settlement - Credit").
   - In other words: German interest → "Coupon", English interest → "Interest".
6. For Dividends, Coupons, Interest: include SubjectInstrument with the security that generates the income. The SubjectInstrument is the security itself (Type="Security"), with its name, QuoteType, and references (Valor, ISIN, etc.).
7. For Buy/Sell transactions: SubjectInstrument is null. The security appears as a Movement.
8. Security movement Amounts MUST be an empty array []. Fee/charge breakdown goes ONLY in the Account movement.
9. Include all fee/tax/charge lines even when their value is 0.00.
10. Do NOT include "Brutto"/"Gross"/"Netto"/"Net" as Amounts when they are computed totals that equal the sum of other lines. Only include them when they are the ONLY amount line present (e.g. a single "Brutto" line with no fee breakdown). For Dividends/Interest/Coupons that show only a gross amount and taxes, include the gross ("Brutto"/"Betrag") and tax lines. But for Buy/Sell with separate fee lines, do NOT include the "Total Kurswert"/"Kurswert"/"Transaction amount" if there are also fee/stamp lines — wait, actually DO include the gross/kurswert as it IS a distinct line item. ONLY exclude "Netto"/"Net" summary lines that equal NetQuantity.
11. Dates in ISO 8601 (YYYY-MM-DD).
   - BookDate: the booking/settlement date shown in the document. For LGT: use "Buchungsdatum", NOT "Zahlungsdatum" or "Valutadatum".
   - ValueDate: the value/settlement date ("Valuta", "Valutadatum", "Value date").
   - TradeDate: the trade/execution date. Set to the date the trade was executed. For income (dividends, coupons, interest): TradeDate = ExDate or the date shown as "Ex-Datum" or "Coupondatum". If no explicit trade/execution date is visible, set TradeDate to null.
   - ExDate: the ex-date for dividends/coupons. Set to null for buy/sell.
12. All monetary values use decimal point only (e.g. -51525.00), never thousands separators.
13. Valor is digits only — strip any leading zeros. ISIN is 2 uppercase letters + 9 alphanumeric + 1 check digit.
14. If the document contains additional security identifiers (SecurityNumber, Wertpapierkennnummer, SecuritiesIdentificationNumber), include them as References.
15. Return ONLY a JSON array (even for a single transaction). No markdown fences, no explanation.
16. QuoteType: "Percentage" for bonds (price as % of nominal), "Piece" for equities/ETFs/funds/gold, null if not determinable.
17. Price: extract if explicitly stated, null if not present in the document.

### Examples

#### Alpha Rheintal — Buy Bond
```json
[{"PortfolioNumber":"80 1.859.305.04","BookingCode":"Börsenabrechnung - Kauf","StandardizedCode":"Buy","BookingText":"CHF 50'000.00 2.2588 % Swiss Life Holding AG 2023-26.07.28 Reg S","TradeDate":"2024-05-22","BookDate":"2024-05-22","ValueDate":"2024-05-24","ExDate":null,"Reference":"AUF240522-45777658","Movements":[{"Instrument":{"Type":"Security","Name":"2.2588 % Swiss Life Holding AG 2023-26.07.28 Reg S","QuoteType":null,"References":[{"Key":"Valor","Value":"124230127"},{"Key":"ISIN","Value":"CH1242301278"}]},"NetQuantity":50000,"Price":null,"PriceCurrency":null,"Amounts":[]},{"Instrument":{"Type":"Account","Name":"Money Account CHF","QuoteType":"Piece","References":[{"Key":"Number","Value":"16 1.859.239.02"}]},"NetQuantity":-52501.95,"Price":1,"PriceCurrency":"CHF","Amounts":[{"AmountCode":"Total Kurswert","StandardizedCode":"Gross","Quantity":-51525.00,"Currency":"CHF"},{"AmountCode":"2.2588 % Marchzins für 298 Tage","StandardizedCode":"Accrued Interest","Quantity":-934.90,"Currency":"CHF"},{"AmountCode":"Eidg. Umsatz Stempel","StandardizedCode":"Stamp Duty","Quantity":-39.35,"Currency":"CHF"},{"AmountCode":"Börsengebühren","StandardizedCode":"Exchange Fee","Quantity":-2.70,"Currency":"CHF"},{"AmountCode":"Courtage","StandardizedCode":"Broker Fee","Quantity":0.00,"Currency":"CHF"}]}],"SubjectInstrument":null}]
```

#### Alpha Rheintal — Dividend (with SubjectInstrument)
```json
[{"PortfolioNumber":"80 1.859.305.04","BookingCode":"Dividende","StandardizedCode":"Dividend","BookingText":"Zurich Insurance Group AG Dividende CHF 26.00","TradeDate":"2024-04-12","BookDate":"2024-04-16","ValueDate":"2024-04-16","ExDate":"2024-04-12","Reference":"CA20240416/95827","Movements":[{"Instrument":{"Type":"Account","Name":"Money Account CHF","QuoteType":"Piece","References":[{"Key":"Number","Value":"16 1.859.239.02"}]},"NetQuantity":1757.60,"Price":1,"PriceCurrency":"CHF","Amounts":[{"AmountCode":"Brutto","StandardizedCode":"Gross","Quantity":2704.00,"Currency":"CHF"},{"AmountCode":"Verrechnungssteuer 35%","StandardizedCode":"Withholding Tax","Quantity":-946.40,"Currency":"CHF"}]}],"SubjectInstrument":{"Type":"Security","Name":"Zurich Insurance Group AG","References":[{"Key":"Valor","Value":"1107539"},{"Key":"ISIN","Value":"CH0011075394"}]}}]
```

#### Alpha Rheintal — Coupon/Interest (with SubjectInstrument)
```json
[{"PortfolioNumber":"80 1.859.305.04","BookingCode":"Zinsgutschrift","StandardizedCode":"Coupon","BookingText":"2.65 % EFIAG - Emissions- und Finanz AG 2023-06.06.2028","TradeDate":"2024-06-06","BookDate":"2024-06-06","ValueDate":"2024-06-06","ExDate":"2024-06-06","Reference":"CA20240606/36055","Movements":[{"Instrument":{"Type":"Account","Name":"Money Account CHF","QuoteType":"Piece","References":[{"Key":"Number","Value":"16 1.859.239.02"}]},"NetQuantity":861.25,"Price":1,"PriceCurrency":"CHF","Amounts":[{"AmountCode":"Brutto","StandardizedCode":"Gross","Quantity":1325.00,"Currency":"CHF"},{"AmountCode":"Verrechnungssteuer 35%","StandardizedCode":"Withholding Tax","Quantity":-463.75,"Currency":"CHF"}]}],"SubjectInstrument":{"Type":"Security","Name":"2.65 % EFIAG - Emissions- und Finanz AG 2023-06.06.2028","QuoteType":"Percentage","References":[{"Key":"Valor","Value":"126488738"},{"Key":"ISIN","Value":"CH1264887386"}]}}]
```

#### Bank Frick — Buy ETF (with IBAN in account refs)
```json
[{"PortfolioNumber":"0103368/000","BookingCode":"Börse: Kauf","StandardizedCode":"Buy","BookingText":"INVESCO MARKETS II PLC MSCI WORLD EQUAL WEIGHT ETF","TradeDate":"2025-03-21","BookDate":"2025-03-21","ValueDate":"2025-03-25","ExDate":null,"Reference":"ACT 120-1269659","Movements":[{"Instrument":{"Type":"Security","Name":"INVESCO MARKETS II PLC MSCI WORLD EQUAL WEIGHT ETF","QuoteType":"Piece","References":[{"Key":"Valor","Value":"135860115"},{"Key":"ISIN","Value":"IE000OEF25S1"}]},"NetQuantity":13000,"Price":5.3,"PriceCurrency":"USD","Amounts":[]},{"Instrument":{"Type":"Account","Name":"Money Account USD","QuoteType":"Piece","References":[{"Key":"Number","Value":"0103368/001.000.840"},{"Key":"IBAN","Value":"LI41 0881 1010 3368 K000 U"}]},"NetQuantity":-69027.47,"Price":1,"PriceCurrency":"USD","Amounts":[{"AmountCode":"Fremde Courtage","StandardizedCode":"Foreign Commission","Quantity":-24.12,"Currency":"USD"},{"AmountCode":"Eidg. Stempelgebühren","StandardizedCode":"Stamp Duty","Quantity":-103.35,"Currency":"USD"}]}],"SubjectInstrument":null}]
```

#### Bank Frick — Redemption
```json
[{"PortfolioNumber":"0103368/000","BookingCode":"Redemption","StandardizedCode":"Redemption","BookingText":"VEREINIGTE STAATEN VON AMERIKA TREASURY BILL","TradeDate":"2025-03-13","BookDate":"2025-03-13","ValueDate":"2025-03-13","ExDate":null,"Reference":"RBT 120-1268181","Movements":[{"Instrument":{"Type":"Security","Name":"USD 0,000 %  12.09.24 - 13.03.25 VEREINIGTE STAATEN VON AMERIKA TREASURY BILL","QuoteType":"Percentage","References":[{"Key":"Valor","Value":"138037646"},{"Key":"ISIN","Value":"US912797MT14"}]},"NetQuantity":-1730000,"Price":100,"PriceCurrency":"USD","Amounts":[]},{"Instrument":{"Type":"Account","Name":"Money Account USD","QuoteType":"Piece","References":[{"Key":"Number","Value":"0103368/001.000.840"},{"Key":"IBAN","Value":"LI41 0881 1010 3368 K000 U"}]},"NetQuantity":1730000,"Price":1,"PriceCurrency":"USD","Amounts":[]}],"SubjectInstrument":null}]
```

#### Julius Baer — Buy Bond (English, with IBAN + accrued interest)
```json
[{"PortfolioNumber":"0227.2029 02.01","BookingCode":"Your purchase","StandardizedCode":"Buy","BookingText":"5.05 % NOTES MAGNA INTERNATIONAL INC 2024/14-MAR-2029","TradeDate":"2025-07-22","BookDate":"2025-07-22","ValueDate":"2025-07-23","ExDate":null,"Reference":"BAU.25246.02511.00","Movements":[{"Instrument":{"Type":"Security","Name":"MAGNA INTERNATIONAL INC 5.05 % NOTES 2024/14-MAR-2029","QuoteType":"Percentage","References":[{"Key":"Valor","Value":"133576995"},{"Key":"ISIN","Value":"US559222BA12"}]},"NetQuantity":30000,"Price":101.853,"PriceCurrency":"USD","Amounts":[]},{"Instrument":{"Type":"Account","Name":"Money Account USD","QuoteType":"Piece","References":[{"Key":"Number","Value":"0227.2029 2120.333.01"},{"Key":"IBAN","Value":"CH65 0851 5022 7202 9200 1"}]},"NetQuantity":-31145.43,"Price":1,"PriceCurrency":"USD","Amounts":[{"AmountCode":"Transaction amount","StandardizedCode":"Gross","Quantity":-30555.90,"Currency":"USD"},{"AmountCode":"Interest 14.03.2025 - 23.07.2025 (129 Days)","StandardizedCode":"Accrued Interest","Quantity":-542.88,"Currency":"USD"},{"AmountCode":"Federal stamp duty","StandardizedCode":"Stamp Duty","Quantity":-46.65,"Currency":"USD"}]}],"SubjectInstrument":null}]
```

#### Julius Baer — Fee
```json
[{"PortfolioNumber":"0227.2029 02.01","BookingCode":"Fees","StandardizedCode":"Fee","BookingText":"Fees for period of 01.01.2025 - 31.03.2025","TradeDate":"2025-03-13","BookDate":"2025-03-13","ValueDate":"2025-03-21","ExDate":null,"Reference":"TO/32834/000094/800/10/06","Movements":[{"Instrument":{"Type":"Account","Name":"Money Account USD","QuoteType":"Piece","References":[{"Key":"IBAN","Value":"CH65 0851 5022 7202 9200 1"},{"Key":"Number","Value":"0227.2029 2120.333.01"}]},"NetQuantity":-969.60,"Price":1,"PriceCurrency":"USD","Amounts":[{"AmountCode":"TRADING FEE","StandardizedCode":"Trading Fee","Quantity":-969.60,"Currency":"USD"}]}],"SubjectInstrument":null}]
```

#### LGT — Buy ETF (with Wertpapierkennnummer)
```json
[{"PortfolioNumber":"0011124.001","BookingCode":"Abrechnung Kauf","StandardizedCode":"Buy","BookingText":"Vanguard Funds PLC - Vanguard USD Emerging Markets Government Bond UCITS ETF Class USD","TradeDate":"2025-08-24","BookDate":"2025-08-27","ValueDate":"2025-08-29","ExDate":null,"Reference":"639095551","Movements":[{"Instrument":{"Type":"Security","Name":"Vanguard USD Emerging Markets Government Bond UCITS ETF Class USD","QuoteType":"Piece","References":[{"Key":"ISIN","Value":"IE00BGYVCB81"},{"Key":"Valor","Value":"45828041"},{"Key":"Wertpapierkennnummer","Value":"A2PCCJ"}]},"NetQuantity":450,"Price":60.233982,"PriceCurrency":"USD","Amounts":[]},{"Instrument":{"Type":"Account","Name":"Money Account USD","QuoteType":"Piece","References":[{"Key":"Number","Value":"0011124.056"}]},"NetQuantity":-27145.95,"Price":1,"PriceCurrency":"USD","Amounts":[{"AmountCode":"Kurswert","StandardizedCode":"Gross","Quantity":-27105.29,"Currency":"USD"},{"AmountCode":"Eidg. Umsatzabgabe","StandardizedCode":"Stamp Duty","Quantity":-40.66,"Currency":"USD"}]}],"SubjectInstrument":null}]
```

#### LGT — Dividend (null TradeDate, ExDate set)
```json
[{"PortfolioNumber":"0011124.001","BookingCode":"Barausschüttung","StandardizedCode":"Dividend","BookingText":"ASML Holding NV","TradeDate":null,"BookDate":"2025-02-10","ValueDate":"2025-02-19","ExDate":"2025-02-10","Reference":"586567987","Movements":[{"Instrument":{"Type":"Account","Name":"Money Account EUR","QuoteType":"Piece","References":[{"Key":"Number","Value":"0011124.032"},{"Key":"IBAN","Value":"LI06 0881 0000 0111 2403 2"}]},"NetQuantity":167.96,"Price":1,"PriceCurrency":"EUR","Amounts":[{"AmountCode":"Betrag","StandardizedCode":"Gross","Quantity":197.60,"Currency":"EUR"},{"AmountCode":"Quellensteuer 15 %","StandardizedCode":"Tax","Quantity":-29.64,"Currency":"EUR"}]}],"SubjectInstrument":{"Type":"Security","Name":"ASML Holding NV","QuoteType":"Piece","References":[{"Key":"ISIN","Value":"NL0010273215"},{"Key":"Valor","Value":"19531091"}]}}]
```

#### LGT — Sell Shares (null TradeDate, cross-currency)
```json
[{"PortfolioNumber":"0011124.001","BookingCode":"Abrechnung Verkauf","StandardizedCode":"Sell","BookingText":"Novo Nordisk A/S","TradeDate":null,"BookDate":"2025-01-27","ValueDate":"2025-01-29","ExDate":null,"Reference":"579218509","Movements":[{"Instrument":{"Type":"Security","Name":"Novo Nordisk A/S","QuoteType":"Piece","References":[{"Key":"ISIN","Value":"DK0062498333"},{"Key":"Valor","Value":"129508879"},{"Key":"Wertpapierkennnummer","Value":"A3EU6F"}]},"NetQuantity":-465,"Price":615.124157,"PriceCurrency":"DKK","Amounts":[]},{"Instrument":{"Type":"Account","Name":"EUR Konto 0011124.032","QuoteType":"Piece","References":[{"Key":"Number","Value":"0011124.032"}]},"NetQuantity":38153.29,"Price":1,"PriceCurrency":"EUR","Amounts":[{"AmountCode":"Kurs wert","StandardizedCode":"Gross","Quantity":285603.69,"Currency":"DKK"},{"AmountCode":"Eidg. Umsatzabgabe","StandardizedCode":"Stamp Duty","Quantity":-429.04,"Currency":"DKK"}]}],"SubjectInstrument":null}]
```

#### Alpha Rheintal — Sell ETF (negative NetQuantity)
```json
[{"PortfolioNumber":"80 1.859.305.04","BookingCode":"Börsenabrechnung - Verkauf","StandardizedCode":"Sell","BookingText":"389 Anteile -A- iShares ETF (CH) - iShares Core CHF Corporate Bond ETF (CH)","TradeDate":"2024-04-05","BookDate":"2024-04-05","ValueDate":"2024-04-09","ExDate":null,"Reference":"AUF240405-45634416","Movements":[{"Instrument":{"Type":"Security","Name":"iShares Core CHF Corporate Bond ETF (CH)","QuoteType":"Piece","References":[{"Key":"Valor","Value":"22697681"},{"Key":"ISIN","Value":"CH0226976816"}]},"NetQuantity":-389,"Price":94.6561,"PriceCurrency":"CHF","Amounts":[]},{"Instrument":{"Type":"Account","Name":"Money Account CHF","QuoteType":"Piece","References":[{"Key":"Number","Value":"16 1.859.239.02"}]},"NetQuantity":36793.40,"Price":1,"PriceCurrency":"CHF","Amounts":[{"AmountCode":"Total Kurswert","StandardizedCode":"Gross","Quantity":36821.20,"Currency":"CHF"},{"AmountCode":"Eidg. Umsatz Stempel","StandardizedCode":"Stamp Duty","Quantity":-27.60,"Currency":"CHF"},{"AmountCode":"Börsengebühren","StandardizedCode":"Exchange Fee","Quantity":-0.20,"Currency":"CHF"},{"AmountCode":"Courtage","StandardizedCode":"Broker Fee","Quantity":0.00,"Currency":"CHF"}]}],"SubjectInstrument":null}]
```
"""


# ------------------------------------------------------------------ #
# UC2 — Statement system prompt
# ------------------------------------------------------------------ #
STATEMENT_SYSTEM_PROMPT = """\
You are a document classification and header extraction system for Swiss and Liechtenstein bank statements.

Given document image(s), extract ONLY the statement header and metadata — NOT individual transactions.

### JSON Schema

Return a single JSON object:

```json
{
  "createdby": "DYDON",
  "processingdate": "",
  "Bankname": "<full bank name from document header>",
  "BankIdentifiyer": "<bank code or identifier number>",
  "Items": [
    {
      "amount": "",
      "bookDate": "<DD.MM.YYYY — statement date>",
      "accountNo": "<account number or empty string>",
      "accountCurrencyISO": "",
      "portfolioNo": "<portfolio number or empty string>",
      "languageCodeISO": "<de|en|fr|it — document language>",
      "transactionDetails": "<Kontoauszug|Vermögensaufstellung|etc.>",
      "debitCredit": "",
      "valueDate": "<DD.MM.YYYY — value date>",
      "customerNo": "",
      "iban": "<full IBAN if present, or empty string>",
      "customerName": "<customer or entity name>",
      "securityISIN": "",
      "ordernumber": "",
      "Pages": "<total page count as string>",
      "bankstatementID": "<statement identifier code or empty string>",
      "documenttyp": "<see mapping below>"
    }
  ]
}
```

### documenttyp mapping

- "KTOASZ" — for Kontoauszug / account statement / Kontokorrentauszug
- "VEMASZDPB" — for Vermögensaufstellung / asset statement / portfolio statement

### Rules

1. Extract header/metadata information ONLY. Do NOT extract individual transaction lines.
2. createdby is ALWAYS "DYDON" (constant).
3. processingdate: leave as empty string (will be filled programmatically).
4. Dates in DD.MM.YYYY format (European format, NOT ISO 8601).
5. Pages: count total pages in the document, return as string.
6. Items typically has 1 entry per document.
7. Many fields may be empty strings — that is expected.
8. languageCodeISO: detect from document language (de=German, en=English, fr=French, it=Italian).
9. transactionDetails: use the document title/type (e.g. "Kontoauszug", "Vermögensaufstellung", "Kontoauszug CHF").
10. Return ONLY a JSON object. No markdown fences, no explanation.

### Examples

#### Alpha Rheintal — Kontoauszug (Account Statement)
```json
{"createdby":"DYDON","processingdate":"","Bankname":"Alpha RHEINTAL Bank AG","BankIdentifiyer":"161.859","Items":[{"amount":"","bookDate":"30.11.2024","accountNo":"161.859.239.02","accountCurrencyISO":"","portfolioNo":"","languageCodeISO":"de","transactionDetails":"Kontoauszug","debitCredit":"","valueDate":"30.11.2024","customerNo":"","iban":"CH69 0692 0016 1859 2390 2","customerName":"FERWI STIFTUNG","securityISIN":"","ordernumber":"","Pages":"1","bankstatementID":"","documenttyp":"KTOASZ"}]}
```

#### Alpha Rheintal — Vermögensaufstellung (Asset Statement)
```json
{"createdby":"DYDON","processingdate":"","Bankname":"Alpha RHEINTAL Bank AG","BankIdentifiyer":"161.859","Items":[{"amount":"","bookDate":"31.12.2024","accountNo":"258.291.103.04","accountCurrencyISO":"","portfolioNo":"","languageCodeISO":"de","transactionDetails":"Vermögensaufstellung","debitCredit":"","valueDate":"31.12.2024","customerNo":"","iban":"CH97 0692 0025 8291 1030 4","customerName":"FERWI STIFTUNG","securityISIN":"","ordernumber":"","Pages":"25","bankstatementID":"","documenttyp":"VEMASZDPB"}]}
```

#### Rahn & Bodmer — Kontoauszug (Account Statement)
```json
{"createdby":"DYDON","processingdate":"","Bankname":"Rahn & Bodmer, Banquiers","BankIdentifiyer":"1562018","Items":[{"amount":"","bookDate":"30.11.2025","accountNo":"1562018-019 CHF","accountCurrencyISO":"","portfolioNo":"1562018-701","languageCodeISO":"de","transactionDetails":"Kontoauszug CHF","debitCredit":"","valueDate":"01.12.2025","customerNo":"","iban":"CH64 0877 9001 5620 1801 9","customerName":"KREBS & SKORPION STIFTUNG","securityISIN":"","ordernumber":"","Pages":"1","bankstatementID":"mth_acc + KK-AZ","documenttyp":"KTOASZ"}]}
```

#### Rahn & Bodmer — Vermögensaufstellung (Asset Statement)
```json
{"createdby":"DYDON","processingdate":"","Bankname":"Rahn & Bodmer, Banquiers","BankIdentifiyer":"1562018","Items":[{"amount":"","bookDate":"30.11.2025","accountNo":"","accountCurrencyISO":"","portfolioNo":"1562018-701","languageCodeISO":"de","transactionDetails":"Vermögensaufstellung","debitCredit":"","valueDate":"01.12.2025","customerNo":"","iban":"","customerName":"KREBS & SKORPION STIFTUNG","securityISIN":"","ordernumber":"","Pages":"28","bankstatementID":"stmt_acc_pfpro_perfpro_m + RP-AZ","documenttyp":"VEMASZDPB"}]}
```
"""


# ------------------------------------------------------------------ #
# PDF helpers
# ------------------------------------------------------------------ #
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


async def call_qwen_transactions(images_b64: list[str], pdf_text: str = "") -> tuple[str, list[dict]]:
    """Extract transactions from document images + embedded text."""
    user_text = (
        "Extract all financial transactions from the above bank document. "
        "Return ONLY a valid JSON array of transaction objects matching the schema exactly. "
        "Use ISO 8601 dates (YYYY-MM-DD) or null. "
        "Include all fee lines even if their value is 0.00. "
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
    # Post-process: strip leading zeros from Valor numbers
    for txn in parsed:
        for mov in txn.get("Movements", []):
            for ref in mov.get("Instrument", {}).get("References", []):
                if ref.get("Key") == "Valor" and ref.get("Value"):
                    ref["Value"] = ref["Value"].lstrip("0") or "0"
        si = txn.get("SubjectInstrument")
        if si:
            for ref in si.get("References", []):
                if ref.get("Key") == "Valor" and ref.get("Value"):
                    ref["Value"] = ref["Value"].lstrip("0") or "0"
    return raw_reply, parsed


VERIFICATION_PROMPT = """\
You are a financial data verification system. You are given:
1. A JSON extraction result from a bank document
2. The exact text extracted from the PDF

Your task: verify every field in the JSON against the PDF text and correct any errors.

Focus especially on:
- ISIN codes (must be exactly 12 characters: 2-letter country + 9 alphanumeric + 1 check digit with valid Luhn checksum)
- Valor numbers (must match exactly what appears in the PDF text after "Valor:" or "Valorennummer:")
- Dates (BookDate, ValueDate, TradeDate, ExDate) — must match the PDF text exactly
- Portfolio numbers and account numbers — must match the PDF text exactly
- Reference numbers — must match the PDF text exactly
- Amounts/quantities — must match the PDF text exactly

Return ONLY the corrected JSON array. If everything is correct, return the same JSON unchanged.
Do NOT add explanations or markdown fences.
"""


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


# ------------------------------------------------------------------ #
# ISO & regex validators
# ------------------------------------------------------------------ #
def _v(field: str, value: str, rule: str, passed: bool, message: str) -> ValidationItem:
    return ValidationItem(field=field, value=value, rule=rule, passed=passed, message=message)


def validate_iso8601_date(value: str, field_path: str) -> ValidationItem:
    if not RE_ISO_DATE.match(value):
        return _v(field_path, value, "ISO 8601", False, "Date must be YYYY-MM-DD format")
    try:
        date.fromisoformat(value)
        return _v(field_path, value, "ISO 8601", True, "Valid ISO 8601 date")
    except ValueError:
        return _v(field_path, value, "ISO 8601", False, f"Invalid calendar date: {value}")


def validate_eu_date(value: str, field_path: str) -> ValidationItem:
    if not RE_EU_DATE.match(value):
        return _v(field_path, value, "EU Date", False, "Date must be DD.MM.YYYY format")
    try:
        parts = value.split(".")
        date(int(parts[2]), int(parts[1]), int(parts[0]))
        return _v(field_path, value, "EU Date", True, "Valid European date")
    except ValueError:
        return _v(field_path, value, "EU Date", False, f"Invalid calendar date: {value}")


def validate_currency(value: str, field_path: str) -> ValidationItem:
    if not RE_CURRENCY.match(value):
        return _v(field_path, value, "ISO 4217", False, "Currency must be exactly 3 uppercase letters")
    if value not in VALID_CURRENCIES:
        return _v(field_path, value, "ISO 4217", False, f"Unknown ISO 4217 currency code: {value}")
    return _v(field_path, value, "ISO 4217", True, "Valid ISO 4217 currency")


def validate_country_code(value: str, field_path: str) -> ValidationItem:
    code = value[:2].upper()
    if code in VALID_COUNTRY_CODES:
        return _v(field_path, code, "ISO 3166", True, f"Valid ISO 3166 country code: {code}")
    return _v(field_path, code, "ISO 3166", False, f"Unknown ISO 3166 country code: {code}")


def validate_iban(value: str, field_path: str) -> list[ValidationItem]:
    results = []
    cleaned = value.replace(" ", "").upper()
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
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = ""
    for ch in rearranged:
        numeric += str(ord(ch) - ord("A") + 10) if ch.isalpha() else ch
    checksum_ok = int(numeric) % 97 == 1
    results.append(_v(field_path, value, "ISO 7064", checksum_ok,
                      "Valid IBAN checksum (mod-97)" if checksum_ok else "IBAN checksum failed (mod-97 != 1)"))
    return results


def validate_numerical_value(value: float, field_path: str) -> ValidationItem:
    str_val = str(value)
    if RE_DECIMAL_CLEAN.match(str_val):
        return _v(field_path, str_val, "ISO 20022-9", True, "Valid decimal format")
    return _v(field_path, str_val, "ISO 20022-9", False, "Invalid decimal format")


def compute_isin_check_digit(isin_without_check: str) -> str:
    """Compute ISIN check digit using double-add-double (Luhn on letters→digits)."""
    digits_str = ""
    for ch in isin_without_check.upper():
        if ch.isdigit():
            digits_str += ch
        elif ch.isalpha():
            digits_str += str(ord(ch) - ord("A") + 10)
    # Luhn algorithm
    total = 0
    for i, d in enumerate(reversed(digits_str)):
        n = int(d)
        if i % 2 == 0:  # double every other from right
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return str((10 - (total % 10)) % 10)


def validate_isin_checksum(value: str) -> bool:
    """Return True if ISIN has valid Luhn check digit."""
    if not RE_ISIN.match(value) or len(value) != 12:
        return False
    expected = compute_isin_check_digit(value[:11])
    return value[11] == expected


def validate_isin(value: str, field_path: str) -> list[ValidationItem]:
    results = []
    if RE_ISIN.match(value):
        results.append(_v(field_path, value, "ISIN regex", True, "Valid ISIN format"))
    else:
        results.append(_v(field_path, value, "ISIN regex", False,
                          "ISIN must be 2-letter country + 9 alphanumeric + 1 check digit"))
    results.append(validate_country_code(value, f"{field_path} (country prefix)"))
    if RE_ISIN.match(value) and len(value) == 12:
        checksum_ok = validate_isin_checksum(value)
        results.append(_v(field_path, value, "ISIN Luhn checksum",
                          checksum_ok,
                          "Valid ISIN checksum" if checksum_ok else "ISIN checksum failed — possible OCR error"))
    return results


def validate_valor(value: str, field_path: str) -> ValidationItem:
    if RE_VALOR.match(value):
        return _v(field_path, value, "Valor regex", True, "Valid Valor (numeric only)")
    return _v(field_path, value, "Valor regex", False, "Valor must be numeric only")


def validate_booking_standardized_code(value: str, field_path: str) -> ValidationItem:
    if value in BOOKING_STANDARDIZED_CODES:
        return _v(field_path, value, "BookingStandardizedCode", True, "Valid standardized code")
    return _v(field_path, value, "BookingStandardizedCode", False,
              f"Unknown BookingStandardizedCode: {value}")


def validate_amount_standardized_code(value: str, field_path: str) -> ValidationItem:
    if value in AMOUNT_STANDARDIZED_CODES:
        return _v(field_path, value, "AmountStandardizedCode", True, "Valid amount standardized code")
    return _v(field_path, value, "AmountStandardizedCode", False,
              f"Unknown AmountStandardizedCode: {value}")


# ------------------------------------------------------------------ #
# Validation orchestrators
# ------------------------------------------------------------------ #
def validate_transactions_v2(transactions: list[Transaction]) -> ValidationReport:
    items: list[ValidationItem] = []

    for i, txn in enumerate(transactions):
        pfx = f"transactions[{i}]"

        # Booking standardized code
        items.append(validate_booking_standardized_code(txn.StandardizedCode, f"{pfx}.StandardizedCode"))

        # Dates
        if txn.TradeDate is not None:
            items.append(validate_iso8601_date(txn.TradeDate, f"{pfx}.TradeDate"))
        items.append(validate_iso8601_date(txn.BookDate, f"{pfx}.BookDate"))
        items.append(validate_iso8601_date(txn.ValueDate, f"{pfx}.ValueDate"))
        if txn.ExDate is not None:
            items.append(validate_iso8601_date(txn.ExDate, f"{pfx}.ExDate"))

        # Movements
        for j, mov in enumerate(txn.Movements):
            mpfx = f"{pfx}.Movements[{j}]"

            if mov.PriceCurrency:
                items.append(validate_currency(mov.PriceCurrency, f"{mpfx}.PriceCurrency"))
            if mov.Price is not None:
                items.append(validate_numerical_value(mov.Price, f"{mpfx}.Price"))
            items.append(validate_numerical_value(mov.NetQuantity, f"{mpfx}.NetQuantity"))

            for k, ref in enumerate(mov.Instrument.References):
                rpfx = f"{mpfx}.Instrument.References[{k}]"
                if ref.Key == "ISIN":
                    items.extend(validate_isin(ref.Value, f"{rpfx}.Value"))
                elif ref.Key == "Valor":
                    items.append(validate_valor(ref.Value, f"{rpfx}.Value"))
                elif ref.Key == "IBAN":
                    items.extend(validate_iban(ref.Value, f"{rpfx}.Value"))

            for k, amt in enumerate(mov.Amounts):
                apfx = f"{mpfx}.Amounts[{k}]"
                items.append(validate_amount_standardized_code(amt.StandardizedCode, f"{apfx}.StandardizedCode"))
                items.append(validate_currency(amt.Currency, f"{apfx}.Currency"))
                items.append(validate_numerical_value(amt.Quantity, f"{apfx}.Quantity"))

        # SubjectInstrument
        if txn.SubjectInstrument:
            for k, ref in enumerate(txn.SubjectInstrument.References):
                rpfx = f"{pfx}.SubjectInstrument.References[{k}]"
                if ref.Key == "ISIN":
                    items.extend(validate_isin(ref.Value, f"{rpfx}.Value"))
                elif ref.Key == "Valor":
                    items.append(validate_valor(ref.Value, f"{rpfx}.Value"))

    passed = sum(1 for it in items if it.passed)
    return ValidationReport(total_checks=len(items), passed=passed, failed=len(items) - passed, items=items)


def validate_statement(statement: StatementResult) -> ValidationReport:
    items: list[ValidationItem] = []

    # createdby
    items.append(_v("createdby", statement.createdby, "Constant",
                     statement.createdby == "DYDON", "createdby must be DYDON"))

    # Bankname non-empty
    items.append(_v("Bankname", statement.Bankname, "Required",
                     bool(statement.Bankname), "Bankname must not be empty"))

    for i, item in enumerate(statement.Items):
        ipfx = f"Items[{i}]"

        if item.bookDate:
            items.append(validate_eu_date(item.bookDate, f"{ipfx}.bookDate"))
        if item.valueDate:
            items.append(validate_eu_date(item.valueDate, f"{ipfx}.valueDate"))

        if item.languageCodeISO:
            valid_lang = item.languageCodeISO in {"de", "en", "fr", "it"}
            items.append(_v(f"{ipfx}.languageCodeISO", item.languageCodeISO, "Language",
                           valid_lang, "Valid language" if valid_lang else "Must be de/en/fr/it"))

        if item.iban:
            items.extend(validate_iban(item.iban, f"{ipfx}.iban"))

        if item.Pages:
            try:
                p = int(item.Pages)
                items.append(_v(f"{ipfx}.Pages", item.Pages, "Pages",
                               p > 0, "Valid page count" if p > 0 else "Pages must be positive"))
            except ValueError:
                items.append(_v(f"{ipfx}.Pages", item.Pages, "Pages", False, "Pages must be a number"))

        if item.documenttyp:
            valid_doc = item.documenttyp in {"KTOASZ", "VEMASZDPB", "EAZBLG", "DIVBLG"}
            items.append(_v(f"{ipfx}.documenttyp", item.documenttyp, "DocumentType",
                           valid_doc, "Valid document type" if valid_doc else "Unknown documenttyp"))

    passed = sum(1 for it in items if it.passed)
    return ValidationReport(total_checks=len(items), passed=passed, failed=len(items) - passed, items=items)


# ------------------------------------------------------------------ #
# Extraction pipelines
# ------------------------------------------------------------------ #
async def _run_transaction_extraction(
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

    # Extract embedded text from PDF for hybrid text+vision approach
    pdf_text = pdf_extract_text(pdf_bytes)

    raw_reply, raw_transactions = await call_qwen_transactions(images, pdf_text=pdf_text)

    # LLM verification pass: send extraction back for cross-check against PDF text
    raw_transactions = await verify_extraction_with_llm(raw_transactions, pdf_text, images)

    # Post-process: strip leading zeros from Valor (also needed after verification)
    for txn in raw_transactions:
        for mov in txn.get("Movements", []):
            for ref in mov.get("Instrument", {}).get("References", []):
                if ref.get("Key") == "Valor" and ref.get("Value"):
                    ref["Value"] = ref["Value"].lstrip("0") or "0"
        si = txn.get("SubjectInstrument")
        if si:
            for ref in si.get("References", []):
                if ref.get("Key") == "Valor" and ref.get("Value"):
                    ref["Value"] = ref["Value"].lstrip("0") or "0"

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


async def _run_statement_extraction(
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

    # For statement header extraction we only need the first page at 150 DPI;
    # large documents (e.g. 28-page Vermögensaufstellung) would exceed context.
    stmt_images = pdf_to_images_b64(pdf_bytes, dpi=150)[:1]

    # Extract text from first page only for statements
    pdf_text = pdf_extract_text(pdf_bytes, max_pages=1)

    raw_reply, raw_statement = await call_qwen_statement(stmt_images, pdf_text=pdf_text)

    statement = StatementResult(**raw_statement) if isinstance(raw_statement, dict) else raw_statement
    statement.createdby = "DYDON"
    statement.processingdate = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M:%S")
    # Override Pages with actual PDF page count (model only sees first page)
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
        "Two use cases:\n"
        "- `POST /extract/transactions` — extract full transaction data from any bank document\n"
        "- `POST /extract/statement` — extract statement header/metadata\n\n"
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
# Endpoints
# ------------------------------------------------------------------ #
@app.get("/health", tags=["system"])
async def health():
    return {"status": "ok", "version": "2.0", "model": VLLM_MODEL, "endpoint": VLLM_BASE_URL}


@app.post("/extract/transactions", response_model=TransactionExtractionResponse, tags=["extraction"])
async def extract_transactions(
    file: UploadFile = File(..., description="PDF bank document"),
    db: AsyncSession = Depends(get_db),
):
    """Extract financial transactions from a bank document."""
    return await _run_transaction_extraction(file, db, include_raw=False)


@app.post("/extract/transactions/debug", response_model=TransactionDebugResponse, tags=["extraction"])
async def extract_transactions_debug(
    file: UploadFile = File(..., description="PDF bank document"),
    db: AsyncSession = Depends(get_db),
):
    """Extract transactions with raw model response for debugging."""
    return await _run_transaction_extraction(file, db, include_raw=True)


@app.post("/extract/statement", response_model=StatementExtractionResponse, tags=["extraction"])
async def extract_statement(
    file: UploadFile = File(..., description="PDF bank statement"),
    db: AsyncSession = Depends(get_db),
):
    """Extract statement header/metadata from a bank statement."""
    return await _run_statement_extraction(file, db, include_raw=False)


@app.post("/extract/statement/debug", response_model=StatementDebugResponse, tags=["extraction"])
async def extract_statement_debug(
    file: UploadFile = File(..., description="PDF bank statement"),
    db: AsyncSession = Depends(get_db),
):
    """Extract statement header with raw model response for debugging."""
    return await _run_statement_extraction(file, db, include_raw=True)


# ------------------------------------------------------------------ #
# CRUD endpoints
# ------------------------------------------------------------------ #
@app.get("/extractions", response_model=list[ExtractionSummary], tags=["history"])
async def list_extractions(db: AsyncSession = Depends(get_db)):
    rows = await db.execute(
        select(Extraction.id, Extraction.filename, Extraction.created_at)
        .order_by(Extraction.created_at.desc())
    )
    return [
        ExtractionSummary(id=str(r.id), filename=r.filename, created_at=r.created_at.isoformat())
        for r in rows.all()
    ]


@app.get("/extractions/{extraction_id}", tags=["history"])
async def get_extraction(extraction_id: str, db: AsyncSession = Depends(get_db)):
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
async def delete_extraction(extraction_id: str, db: AsyncSession = Depends(get_db)):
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
