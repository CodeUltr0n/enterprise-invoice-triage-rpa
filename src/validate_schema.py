"""PAD Subflow Simulation: Validate_Schema.

Executes deterministic business-rule validation on extracted invoice records:
required fields, date format, vendor ID & master registry check, tax/GST rate
and arithmetic reconciliation, grand total match, and duplicate detection.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime

from extract_document import InvoiceRecord
from init_config import RPAConfig


@dataclass(frozen=True)
class ValidationResult:
    """Outcome returned by the Validate_Schema subflow (%ValidationResult%)."""

    is_valid: bool
    errors: list[str]

    @property
    def error_summary(self) -> str:
        return "; ".join(self.errors)


def _check_required_fields(record: InvoiceRecord, required_fields: list[str]) -> list[str]:
    missing: list[str] = []
    for field_name in required_fields:
        value = getattr(record, field_name, None)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(field_name)
    if missing:
        return [f"Missing required field(s): {', '.join(missing)}"]
    return []


def _check_vendor(record: InvoiceRecord, config: RPAConfig) -> list[str]:
    errors: list[str] = []
    rules = config.validation_rules

    if record.vendor_id:
        if not re.fullmatch(rules.vendor_id_pattern, record.vendor_id):
            errors.append(
                f"Invalid vendor_id format '{record.vendor_id}' (expected pattern '{rules.vendor_id_pattern}')"
            )
        elif record.vendor_id not in rules.approved_vendors:
            errors.append(f"Unapproved vendor_id '{record.vendor_id}' not found in vendor master")
        elif record.vendor_name:
            expected_name = rules.approved_vendors[record.vendor_id]
            if expected_name.lower() != record.vendor_name.strip().lower():
                errors.append(
                    f"Vendor name mismatch for {record.vendor_id}: "
                    f"got '{record.vendor_name}', expected '{expected_name}'"
                )
    return errors


def _check_financial_math(record: InvoiceRecord, config: RPAConfig) -> list[str]:
    errors: list[str] = []
    rules = config.validation_rules

    if record.currency and record.currency.upper() not in rules.supported_currencies:
        errors.append(
            f"Unsupported currency '{record.currency}' (allowed: {', '.join(rules.supported_currencies)})"
        )

    if record.subtotal is not None and record.subtotal <= 0:
        errors.append(f"Subtotal must be positive, got {record.subtotal:.2f}")
    if record.tax_amount is not None and record.tax_amount < 0:
        errors.append(f"Tax amount cannot be negative, got {record.tax_amount:.2f}")
    if record.total_amount is not None and record.total_amount <= 0:
        errors.append(f"Total amount must be positive, got {record.total_amount:.2f}")

    if record.tax_rate is not None and not any(
        math.isclose(record.tax_rate, allowed, abs_tol=1e-4) for allowed in rules.allowed_tax_rates
    ):
        allowed_pct = ", ".join(f"{r * 100:.0f}%" for r in rules.allowed_tax_rates)
        errors.append(f"Unsupported tax rate {record.tax_rate * 100:.2f}% (allowed: {allowed_pct})")

    if record.subtotal is not None and record.tax_rate is not None and record.tax_amount is not None:
        expected_tax = round(record.subtotal * record.tax_rate, 2)
        if abs(record.tax_amount - expected_tax) > rules.amount_tolerance:
            errors.append(
                f"Tax calculation mismatch: extracted {record.tax_amount:.2f}, "
                f"expected {expected_tax:.2f} ({record.subtotal:.2f} * {record.tax_rate * 100:.1f}%)"
            )

    if record.subtotal is not None and record.tax_amount is not None and record.total_amount is not None:
        expected_total = round(record.subtotal + record.tax_amount, 2)
        if abs(record.total_amount - expected_total) > rules.amount_tolerance:
            errors.append(
                f"Total mismatch: extracted {record.total_amount:.2f}, "
                f"expected {expected_total:.2f} (subtotal {record.subtotal:.2f} + tax {record.tax_amount:.2f})"
            )

    return errors


def validate_schema(
    record: InvoiceRecord,
    config: RPAConfig,
    existing_invoice_ids: set[str] | None = None,
) -> ValidationResult:
    """Validate an extracted InvoiceRecord against business and schema rules."""
    errors: list[str] = []
    errors.extend(_check_required_fields(record, config.validation_rules.required_fields))

    if record.invoice_date:
        try:
            datetime.strptime(record.invoice_date, "%Y-%m-%d")
        except ValueError:
            errors.append(f"Invalid invoice_date '{record.invoice_date}' (expected YYYY-MM-DD)")

    if record.invoice_number and existing_invoice_ids is not None:
        if record.invoice_number in existing_invoice_ids:
            errors.append(f"Duplicate invoice detected: '{record.invoice_number}' already processed")

    errors.extend(_check_vendor(record, config))
    errors.extend(_check_financial_math(record, config))

    return ValidationResult(is_valid=(len(errors) == 0), errors=errors)
