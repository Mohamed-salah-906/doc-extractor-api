"""
Pydantic models for UC1 (transactions), UC2 (statements), and shared types.
"""

from typing import Optional

from pydantic import BaseModel


# ------------------------------------------------------------------ #
# UC1 — Transaction schema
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
# UC2 — Statement schema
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
# Shared — metadata, validation, responses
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
