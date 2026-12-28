"""PAD Subflow Simulation: Update_Excel_Ledger.

Writes validated invoice rows into a formatted Excel ledger
(output/invoice_ledger.xlsx) with a companion Run_Summary KPI worksheet
(mirroring PAD 'Launch Excel', 'Write to Excel worksheet', and 'Close Excel').
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from extract_document import InvoiceRecord
from init_config import RPAConfig

LEDGER_HEADERS: list[str] = [
    "Correlation ID",
    "Processed Timestamp (UTC)",
    "Invoice Number",
    "Invoice Date",
    "Due Date",
    "PO Number",
    "Vendor ID",
    "Vendor Name",
    "Currency",
    "Subtotal",
    "Tax Rate",
    "Tax Amount",
    "Total Amount",
    "Source File",
    "Validation Status",
]

_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_ZEBRA_FILL = PatternFill(start_color="F7F9FC", end_color="F7F9FC", fill_type="solid")
_APPROVED_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
_APPROVED_FONT = Font(name="Calibri", size=10, bold=True, color="274E13")
_DATA_FONT = Font(name="Calibri", size=10, color="1A1A1A")
_TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="1F4E78")
_SECTION_FONT = Font(name="Calibri", size=11, bold=True, color="1F4E78")
_THIN_SIDE = Side(style="thin", color="D9E1F2")
_CELL_BORDER = Border(left=_THIN_SIDE, right=_THIN_SIDE, top=_THIN_SIDE, bottom=_THIN_SIDE)

_CURRENCY_COLUMNS = {10, 12, 13}  # Subtotal, Tax Amount, Total Amount
_PERCENT_COLUMNS = {11}           # Tax Rate
_CENTER_COLUMNS = {1, 2, 3, 4, 5, 6, 7, 9, 15}


def load_existing_invoice_ids(ledger_path: Path, sheet_name: str = "Invoice_Ledger") -> set[str]:
    """Read previously recorded Invoice Numbers from an existing Excel ledger."""
    if not ledger_path.exists():
        return set()

    workbook = load_workbook(filename=ledger_path, read_only=True, data_only=True)
    try:
        if sheet_name not in workbook.sheetnames:
            return set()
        sheet = workbook[sheet_name]
        rows = sheet.iter_rows(values_only=True)
        headers = next(rows, None)
        if not headers or "Invoice Number" not in headers:
            return set()

        inv_idx = headers.index("Invoice Number")
        return {
            str(row[inv_idx]).strip()
            for row in rows
            if len(row) > inv_idx and row[inv_idx] is not None and str(row[inv_idx]).strip()
        }
    finally:
        workbook.close()


def _style_header_row(sheet, headers: list[str]) -> None:
    sheet.row_dimensions[1].height = 28
    for col_idx, header in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=col_idx, value=header)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _CELL_BORDER
    sheet.freeze_panes = "A2"


def _autofit_columns(sheet, min_width: int = 12, max_width: int = 44) -> None:
    for col_cells in sheet.columns:
        col_idx = col_cells[0].column
        max_len = 0
        for cell in col_cells:
            val_str = str(cell.value or "")
            # Excel formula strings can be longer than rendered KPI values; keep readable floor
            if val_str.startswith("="):
                val_str = "000,000.00"
            max_len = max(max_len, len(val_str))
        sheet.column_dimensions[get_column_letter(col_idx)].width = max(
            min_width, min(max_len + 4, max_width)
        )


def _format_data_row(sheet, row_idx: int) -> None:
    sheet.row_dimensions[row_idx].height = 21
    use_zebra = row_idx % 2 == 1
    for col_idx in range(1, len(LEDGER_HEADERS) + 1):
        cell = sheet.cell(row=row_idx, column=col_idx)
        cell.border = _CELL_BORDER
        cell.font = _DATA_FONT
        if use_zebra:
            cell.fill = _ZEBRA_FILL

        if col_idx in _CURRENCY_COLUMNS:
            cell.number_format = "#,##0.00"
            cell.alignment = Alignment(horizontal="right", vertical="center")
        elif col_idx in _PERCENT_COLUMNS:
            cell.number_format = "0.0%"
            cell.alignment = Alignment(horizontal="right", vertical="center")
        elif col_idx in _CENTER_COLUMNS:
            cell.alignment = Alignment(horizontal="center", vertical="center")
        else:
            cell.alignment = Alignment(horizontal="left", vertical="center")

    status_cell = sheet.cell(row=row_idx, column=len(LEDGER_HEADERS))
    status_cell.fill = _APPROVED_FILL
    status_cell.font = _APPROVED_FONT


def _build_summary_sheet(
    workbook: Workbook,
    config: RPAConfig,
    ledger_last_row: int,
    summary_metrics: dict[str, Any],
) -> None:
    sheet_name = config.excel_settings.summary_sheet_name
    if sheet_name in workbook.sheetnames:
        del workbook[sheet_name]

    summary = workbook.create_sheet(title=sheet_name)
    summary.views.sheetView[0].showGridLines = True

    summary["A1"] = config.solution_name
    summary["A1"].font = _TITLE_FONT
    summary["A2"] = "Automated Batch Execution & Financial Reconciliation Summary"
    summary["A2"].font = Font(name="Calibri", size=10, italic=True, color="595959")

    ledger_name = config.excel_settings.ledger_sheet_name
    has_rows = ledger_last_row >= 2

    kpis: list[tuple[str, Any, str | None]] = [
        ("Execution Environment", config.environment, None),
        ("Last Run Timestamp (UTC)", summary_metrics.get("run_timestamp_utc", ""), None),
        ("Batch Documents Scanned", summary_metrics.get("total_files", 0), "#,##0"),
        ("Batch Approved Count", summary_metrics.get("approved_count", 0), "#,##0"),
        ("Batch Exceptions Routed", summary_metrics.get("exception_count", 0), "#,##0"),
        (
            "Ledger Cumulative Approved Rows",
            f"=COUNTA('{ledger_name}'!C2:C{ledger_last_row})" if has_rows else 0,
            "#,##0",
        ),
        (
            "Ledger Total Subtotal",
            f"=SUM('{ledger_name}'!J2:J{ledger_last_row})" if has_rows else 0.0,
            "#,##0.00",
        ),
        (
            "Ledger Total GST / Tax",
            f"=SUM('{ledger_name}'!L2:L{ledger_last_row})" if has_rows else 0.0,
            "#,##0.00",
        ),
        (
            "Ledger Grand Total",
            f"=SUM('{ledger_name}'!M2:M{ledger_last_row})" if has_rows else 0.0,
            "#,##0.00",
        ),
    ]

    summary["A4"] = "Metric"
    summary["B4"] = "Value"
    for col_idx in (1, 2):
        cell = summary.cell(row=4, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = _CELL_BORDER
    summary.row_dimensions[4].height = 24

    for offset, (label, value, num_format) in enumerate(kpis, start=5):
        summary.row_dimensions[offset].height = 21
        lbl_cell = summary.cell(row=offset, column=1, value=label)
        val_cell = summary.cell(row=offset, column=2, value=value)
        lbl_cell.font = _SECTION_FONT if "Grand Total" in label else _DATA_FONT
        val_cell.font = _SECTION_FONT if "Grand Total" in label else _DATA_FONT
        lbl_cell.border = _CELL_BORDER
        val_cell.border = _CELL_BORDER
        lbl_cell.alignment = Alignment(horizontal="left", vertical="center")
        val_cell.alignment = Alignment(horizontal="right", vertical="center")
        if num_format:
            val_cell.number_format = num_format
        if offset % 2 == 1:
            lbl_cell.fill = _ZEBRA_FILL
            val_cell.fill = _ZEBRA_FILL

    summary.column_dimensions["A"].width = 36
    summary.column_dimensions["B"].width = 28


def update_excel_ledger(
    approved_entries: list[tuple[str, InvoiceRecord]],
    ledger_path: Path,
    config: RPAConfig,
    summary_metrics: dict[str, Any],
    append: bool = False,
) -> int:
    """Write approved InvoiceRecord entries to an Excel ledger workbook and return row count written."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_name = config.excel_settings.ledger_sheet_name

    if append and ledger_path.exists():
        workbook = load_workbook(filename=ledger_path)
        if sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
        else:
            sheet = workbook.create_sheet(title=sheet_name, index=0)
            _style_header_row(sheet, LEDGER_HEADERS)
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_name
        _style_header_row(sheet, LEDGER_HEADERS)

    processed_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    next_row = max(sheet.max_row + 1, 2)

    for correlation_id, record in approved_entries:
        row_values = [
            correlation_id,
            processed_utc,
            record.invoice_number,
            record.invoice_date,
            record.due_date or "",
            record.po_number or "",
            record.vendor_id,
            record.vendor_name,
            record.currency,
            record.subtotal,
            record.tax_rate,
            record.tax_amount,
            record.total_amount,
            record.source_file,
            "APPROVED",
        ]
        for col_idx, value in enumerate(row_values, start=1):
            sheet.cell(row=next_row, column=col_idx, value=value)
        _format_data_row(sheet, next_row)
        next_row += 1

    last_row = max(sheet.max_row, 1)
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(LEDGER_HEADERS))}{last_row}"
    _autofit_columns(sheet)

    _build_summary_sheet(workbook, config, last_row, summary_metrics)
    workbook.save(ledger_path)
    workbook.close()
    return len(approved_entries)
