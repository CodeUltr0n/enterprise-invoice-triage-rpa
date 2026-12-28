"""Minimal pytest suite for the Enterprise Invoice & Email Triage RPA Solution."""

from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path

from openpyxl import load_workbook

from extract_document import extract_document
from init_config import PathsConfig, init_config
from main import run_pipeline
from update_ledger import load_existing_invoice_ids
from validate_schema import validate_schema

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = PROJECT_ROOT / "sample_data"


def test_extract_document_pdf_and_text() -> None:
    pdf_record = extract_document(SAMPLE_DIR / "INV-2026-1001_AcmeCloud.pdf")
    assert pdf_record.file_type == "PDF"
    assert pdf_record.invoice_number == "INV-2026-1001"
    assert pdf_record.vendor_id == "VND-1001"
    assert pdf_record.currency == "USD"
    assert pdf_record.subtotal == 4500.00
    assert pdf_record.tax_rate == 0.18
    assert pdf_record.tax_amount == 810.00
    assert pdf_record.total_amount == 5310.00

    txt_record = extract_document(SAMPLE_DIR / "INV-2026-1003_ApexOfficeSupply.txt")
    assert txt_record.file_type == "TEXT"
    assert txt_record.invoice_number == "INV-2026-1003"
    assert txt_record.vendor_id == "VND-1003"
    assert txt_record.subtotal == 920.00
    assert txt_record.tax_amount == 165.60
    assert txt_record.total_amount == 1085.60


def test_validate_schema_valid_invoice() -> None:
    config = init_config(base_dir=PROJECT_ROOT)
    record = extract_document(SAMPLE_DIR / "INV-2026-1002_NorthstarLogistics.pdf")

    result = validate_schema(record, config, existing_invoice_ids=set())

    assert result.is_valid is True
    assert result.errors == []


def test_validate_schema_mismatched_and_missing_total() -> None:
    config = init_config(base_dir=PROJECT_ROOT)
    mismatched_record = extract_document(SAMPLE_DIR / "INV-2026-1005_OrionHardware.pdf")

    mismatched_result = validate_schema(mismatched_record, config, existing_invoice_ids=set())
    assert mismatched_result.is_valid is False
    assert "Total mismatch" in mismatched_result.error_summary

    missing_total_record = replace(mismatched_record, total_amount=None)
    missing_result = validate_schema(missing_total_record, config, existing_invoice_ids=set())
    assert missing_result.is_valid is False
    assert "Missing required field(s): total_amount" in missing_result.error_summary


def test_validate_schema_duplicate_detection() -> None:
    config = init_config(base_dir=PROJECT_ROOT)
    record = extract_document(SAMPLE_DIR / "INV-2026-1004_VertexConsulting.txt")

    result = validate_schema(
        record,
        config,
        existing_invoice_ids={"INV-2026-1004"},
    )

    assert result.is_valid is False
    assert "Duplicate invoice detected" in result.error_summary


def test_pipeline_exception_routing_and_backoff(tmp_path: Path) -> None:
    base_config = init_config(base_dir=PROJECT_ROOT)
    isolated_config = replace(
        base_config,
        paths=PathsConfig(
            input_dir=SAMPLE_DIR,
            output_dir=tmp_path,
            ledger_filename=base_config.paths.ledger_filename,
            exceptions_filename=base_config.paths.exceptions_filename,
            log_filename=base_config.paths.log_filename,
        ),
    )

    recorded_delays: list[float] = []
    summary = run_pipeline(config=isolated_config, append=False, sleep_fn=recorded_delays.append)

    assert summary.total_files == 5
    assert summary.approved_count == 4
    assert summary.exception_count == 1
    assert summary.exception_files == ["INV-2026-1005_OrionHardware.pdf"]
    assert recorded_delays == [0.5, 1.0, 2.0]

    # Verify formatted Excel ledger contents and persisted invoice IDs
    workbook = load_workbook(summary.ledger_path, data_only=False)
    try:
        assert "Invoice_Ledger" in workbook.sheetnames
        assert "Run_Summary" in workbook.sheetnames
        assert workbook["Invoice_Ledger"].max_row == 5  # 1 header row + 4 approved rows
    finally:
        workbook.close()

    persisted_ids = load_existing_invoice_ids(summary.ledger_path, "Invoice_Ledger")
    assert persisted_ids == {
        "INV-2026-1001",
        "INV-2026-1002",
        "INV-2026-1003",
        "INV-2026-1004",
    }

    # Verify exception queue CSV routing
    with summary.exceptions_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 1
    assert rows[0]["source_file"] == "INV-2026-1005_OrionHardware.pdf"
    assert rows[0]["invoice_number"] == "INV-2026-1005"
    assert rows[0]["exception_type"] == "VALIDATION_ERROR"
    assert rows[0]["retry_count"] == "3"
    assert "Total mismatch" in rows[0]["error_reason"]
    assert rows[0]["queue_status"] == "PENDING_MANUAL_REVIEW"

    # Verify audit log captures subflow execution
    log_text = summary.log_path.read_text(encoding="utf-8")
    assert "[Init_Config]" in log_text
    assert "[Handle_Exception]" in log_text
    assert "[Update_Excel_Ledger]" in log_text
