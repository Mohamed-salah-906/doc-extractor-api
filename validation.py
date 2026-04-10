"""
Validation — ISO date, currency, IBAN, ISIN Luhn checksum, Valor, standardized codes.
"""

from datetime import date

from config import (
    AMOUNT_STANDARDIZED_CODES,
    BOOKING_STANDARDIZED_CODES,
    IBAN_LENGTHS,
    RE_CURRENCY,
    RE_DECIMAL_CLEAN,
    RE_EU_DATE,
    RE_IBAN,
    RE_ISO_DATE,
    RE_ISIN,
    RE_VALOR,
    VALID_COUNTRY_CODES,
    VALID_CURRENCIES,
)
from models import StatementResult, Transaction, ValidationItem, ValidationReport


# ------------------------------------------------------------------ #
# Helpers
# ------------------------------------------------------------------ #
def _v(field: str, value: str, rule: str, passed: bool, message: str) -> ValidationItem:
    return ValidationItem(field=field, value=value, rule=rule, passed=passed, message=message)


# ------------------------------------------------------------------ #
# Individual validators
# ------------------------------------------------------------------ #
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


# ------------------------------------------------------------------ #
# ISIN Luhn checksum
# ------------------------------------------------------------------ #
def compute_isin_check_digit(isin_without_check: str) -> str:
    """Compute ISIN check digit using double-add-double (Luhn on letters->digits)."""
    digits_str = ""
    for ch in isin_without_check.upper():
        if ch.isdigit():
            digits_str += ch
        elif ch.isalpha():
            digits_str += str(ord(ch) - ord("A") + 10)
    total = 0
    for i, d in enumerate(reversed(digits_str)):
        n = int(d)
        if i % 2 == 0:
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

        items.append(validate_booking_standardized_code(txn.StandardizedCode, f"{pfx}.StandardizedCode"))

        if txn.TradeDate is not None:
            items.append(validate_iso8601_date(txn.TradeDate, f"{pfx}.TradeDate"))
        items.append(validate_iso8601_date(txn.BookDate, f"{pfx}.BookDate"))
        items.append(validate_iso8601_date(txn.ValueDate, f"{pfx}.ValueDate"))
        if txn.ExDate is not None:
            items.append(validate_iso8601_date(txn.ExDate, f"{pfx}.ExDate"))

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

    items.append(_v("createdby", statement.createdby, "Constant",
                     statement.createdby == "DYDON", "createdby must be DYDON"))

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
