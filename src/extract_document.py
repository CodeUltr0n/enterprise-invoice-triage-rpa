"""PAD Subflow Simulation: Extract_Document.

Extracts raw text from PDF attachments or text email payloads and parses
structured invoice attributes using regular expressions (mirroring PAD
'Extract text from PDF', 'Read text from file', and 'Parse text' actions).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader


class DocumentExtractionError(Exception):
    """Raised when a document cannot be read or contains no extractable text."""


@dataclass(frozen=True)
class InvoiceRecord:
    """Structured representation of an extracted vendor invoice (%InvoiceRecord%)."""

    source_file: str
    file_type: str
    invoice_number: str | None
    invoice_date: str | None
    due_date: str | None
    po_number: str | None
    vendor_id: str | None
    vendor_name: str | None
    currency: str | None
    subtotal: float | None
    tax_rate: float | None
    tax_amount: float | None
    total_amount: float | None
    raw_text_length: int


_TEXT_PATTERNS: dict[str, re.Pattern[str]] = {
    "vendor_name": re.compile(r"(?im)^Vendor Name\s*:\s*(.+?)\s*$"),
    "vendor_id": re.compile(r"(?im)^Vendor ID\s*:\s*([A-Z0-9-]+)\s*$"),
    "invoice_number": re.compile(r"(?im)^Invoice (?:Number|No\.?|#)\s*:\s*([A-Z0-9-]+)\s*$"),
    "invoice_date": re.compile(r"(?im)^Invoice Date\s*:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*$"),
    "due_date": re.compile(r"(?im)^Due Date\s*:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*$"),
    "po_number": re.compile(r"(?im)^PO (?:Number|No\.?|#)\s*:\s*([A-Z0-9-]+)\s*$"),
    "currency": re.compile(r"(?im)^Currency\s*:\s*([A-Z]{3})\s*$"),
}

_AMOUNT_PATTERNS: dict[str, re.Pattern[str]] = {
    "subtotal": re.compile(r"(?im)^Subtotal\s*:\s*([$€₹]?\s*[0-9,]+(?:\.[0-9]{1,2})?)\s*$"),
    "tax_amount": re.compile(
        r"(?im)^(?:GST\s*/\s*Tax|GST|Tax Amount)(?:\s*\([^)]+\))?\s*:\s*([$€₹]?\s*[0-9,]+(?:\.[0-9]{1,2})?)\s*$"
    ),
    "total_amount": re.compile(
        r"(?im)^(?:Total Amount|Grand Total|Invoice Total)\s*:\s*([$€₹]?\s*[0-9,]+(?:\.[0-9]{1,2})?)\s*$"
    ),
}

_TAX_RATE_PATTERN = re.compile(r"(?im)^Tax Rate\s*:\s*([0-9]+(?:\.[0-9]+)?%?)\s*$")


def _extract_first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def _parse_amount(raw_value: str | None) -> float | None:
    if raw_value is None:
        return None
    cleaned = re.sub(r"[$€₹,\s]", "", raw_value)
    if not cleaned:
        return None
    return round(float(cleaned), 2)


def _parse_tax_rate(raw_value: str | None) -> float | None:
    if raw_value is None:
        return None
    is_percent = "%" in raw_value
    numeric = float(raw_value.replace("%", "").strip())
    # Normalize percentage inputs (e.g., "18%" or "18.0") to decimal form (0.18)
    if is_percent or numeric > 1.0:
        return round(numeric / 100.0, 4)
    return round(numeric, 4)


def read_document_text(file_path: Path) -> tuple[str, str]:
    """Read raw text from a PDF or UTF-8 text invoice file."""
    if not file_path.exists() or not file_path.is_file():
        raise DocumentExtractionError(f"Invoice file not found: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        try:
            reader = PdfReader(str(file_path))
            pages_text = [(page.extract_text() or "") for page in reader.pages]
            raw_text = "\n".join(pages_text).strip()
            file_type = "PDF"
        except Exception as exc:
            raise DocumentExtractionError(f"Failed to read PDF '{file_path.name}': {exc}") from exc
    elif suffix == ".txt":
        try:
            raw_text = file_path.read_text(encoding="utf-8").strip()
            file_type = "TEXT"
        except Exception as exc:
            raise DocumentExtractionError(f"Failed to read text file '{file_path.name}': {exc}") from exc
    else:
        raise DocumentExtractionError(f"Unsupported invoice file extension '{suffix}' for '{file_path.name}'.")

    if not raw_text:
        raise DocumentExtractionError(f"No extractable text found in '{file_path.name}'.")

    return raw_text, file_type


def extract_document(file_path: Path) -> InvoiceRecord:
    """Parse a PDF or text invoice into a structured InvoiceRecord."""
    raw_text, file_type = read_document_text(file_path)

    extracted_text = {
        field_name: _extract_first(pattern, raw_text)
        for field_name, pattern in _TEXT_PATTERNS.items()
    }
    extracted_amounts = {
        field_name: _parse_amount(_extract_first(pattern, raw_text))
        for field_name, pattern in _AMOUNT_PATTERNS.items()
    }
    tax_rate = _parse_tax_rate(_extract_first(_TAX_RATE_PATTERN, raw_text))

    currency = extracted_text["currency"].upper() if extracted_text["currency"] else None

    return InvoiceRecord(
        source_file=file_path.name,
        file_type=file_type,
        invoice_number=extracted_text["invoice_number"],
        invoice_date=extracted_text["invoice_date"],
        due_date=extracted_text["due_date"],
        po_number=extracted_text["po_number"],
        vendor_id=extracted_text["vendor_id"],
        vendor_name=extracted_text["vendor_name"],
        currency=currency,
        subtotal=extracted_amounts["subtotal"],
        tax_rate=tax_rate,
        tax_amount=extracted_amounts["tax_amount"],
        total_amount=extracted_amounts["total_amount"],
        raw_text_length=len(raw_text),
    )
