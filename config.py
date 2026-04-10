"""
Configuration — environment variables, constants, and validation regexes.
"""

import os
import re

# ------------------------------------------------------------------ #
# Qwen / vLLM configuration
# ------------------------------------------------------------------ #
VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "https://nlp-gpu.dydon.net/ollama-api")
VLLM_MODEL = os.getenv("VLLM_MODEL", "qwen3.5-27b")
VLLM_PASSWORD = os.getenv("VLLM_PASSWORD", "9u529Q2$kvL9")
VLLM_MAX_TOKENS = int(os.getenv("VLLM_MAX_TOKENS", "16384"))
VLLM_TEMPERATURE = float(os.getenv("VLLM_TEMPERATURE", "0.1"))
VLLM_MAX_RETRIES = int(os.getenv("VLLM_MAX_RETRIES", "2"))
PDF_DPI = int(os.getenv("PDF_DPI", "200"))

# ------------------------------------------------------------------ #
# API authentication
# ------------------------------------------------------------------ #
API_BEARER_TOKEN = os.getenv("API_BEARER_TOKEN", "dydon-ocr-secret-2024")

HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}
if VLLM_PASSWORD:
    HEADERS["Authorization"] = f"Bearer {VLLM_PASSWORD}"

# ------------------------------------------------------------------ #
# Allowed StandardizedCodes (from .txt files + examples)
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
# ISO validation constants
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

# ------------------------------------------------------------------ #
# Compiled regexes
# ------------------------------------------------------------------ #
RE_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_EU_DATE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
RE_CURRENCY = re.compile(r"^[A-Z]{3}$")
RE_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]+$")
RE_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
RE_VALOR = re.compile(r"^\d+$")
RE_DECIMAL_CLEAN = re.compile(r"^-?\d+(\.\d+)?$")
