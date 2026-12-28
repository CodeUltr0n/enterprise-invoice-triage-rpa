"""PAD Subflow Simulation: Main.

Orchestrates the full Enterprise Invoice & Email Triage RPA pipeline:
Init_Config -> Extract_Document -> Validate_Schema -> Update_Excel_Ledger /
Handle_Exception with bounded exponential-backoff retries and audit logging.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

# Ensure sibling subflow modules resolve whether invoked via `python src/main.py` or `python -m src.main`
_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from exception_handler import handle_exception, initialize_exception_queue
from extract_document import DocumentExtractionError, InvoiceRecord, extract_document
from init_config import RPAConfig, init_config
from update_ledger import load_existing_invoice_ids, update_excel_ledger
from validate_schema import validate_schema

_SUPPORTED_EXTENSIONS = {".pdf", ".txt"}


@dataclass(frozen=True)
class RunSummary:
    """Telemetry returned by a completed Main orchestration run."""

    total_files: int
    approved_count: int
    exception_count: int
    approved_invoice_numbers: list[str]
    exception_files: list[str]
    duration_seconds: float
    ledger_path: Path
    exceptions_path: Path
    log_path: Path


def setup_logger(log_path: Path, level: str = "INFO", append: bool = False) -> logging.Logger:
    """Configure isolated file and console logging for the RPA run."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("enterprise_invoice_rpa")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False

    # Close prior handlers so repeated calls (e.g., across tests) do not leak or duplicate lines
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)

    formatter = logging.Formatter("%(asctime)s | %(levelname)-8s | %(message)s")

    file_handler = logging.FileHandler(log_path, mode="a" if append else "w", encoding="utf-8")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


def _compute_backoff_delay(retry_attempt: int, base_seconds: float, multiplier: float) -> float:
    return round(base_seconds * (multiplier ** (retry_attempt - 1)), 4)


def _discover_staged_invoices(input_dir: Path) -> list[Path]:
    if not input_dir.exists() or not input_dir.is_dir():
        raise FileNotFoundError(f"Staging input directory not found: {input_dir}")
    return sorted(
        path
        for path in input_dir.iterdir()
        if path.is_file() and path.suffix.lower() in _SUPPORTED_EXTENSIONS
    )


def _process_single_invoice(
    file_path: Path,
    correlation_id: str,
    config: RPAConfig,
    existing_invoice_ids: set[str],
    logger: logging.Logger,
    sleep_fn: Callable[[float], None],
) -> InvoiceRecord | None:
    """Execute Extract_Document + Validate_Schema with bounded exponential-backoff retries."""
    max_retries = config.retry_policy.max_retries
    base_sec = config.retry_policy.backoff_base_seconds
    multiplier = config.retry_policy.backoff_multiplier

    last_exception_type = "UNKNOWN_ERROR"
    last_error_reason = "Unspecified processing failure"
    last_record: InvoiceRecord | None = None

    for attempt in range(max_retries + 1):
        try:
            logger.info(
                "[Extract_Document] [%s] Extracting fields from '%s' (attempt %d/%d)",
                correlation_id,
                file_path.name,
                attempt + 1,
                max_retries + 1,
            )
            record = extract_document(file_path)
            last_record = record

            logger.info(
                "[Validate_Schema] [%s] Validating invoice=%s vendor=%s total=%s",
                correlation_id,
                record.invoice_number or "MISSING",
                record.vendor_id or "MISSING",
                f"{record.total_amount:.2f}" if record.total_amount is not None else "MISSING",
            )
            validation = validate_schema(record, config, existing_invoice_ids)

            if validation.is_valid:
                logger.info(
                    "[Validate_Schema] [%s] PASS: %s (%s %.2f)",
                    correlation_id,
                    record.invoice_number,
                    record.currency,
                    record.total_amount,
                )
                return record

            last_exception_type = "VALIDATION_ERROR"
            last_error_reason = validation.error_summary
        except DocumentExtractionError as exc:
            last_exception_type = "EXTRACTION_ERROR"
            last_error_reason = str(exc)
        except Exception as exc:  # noqa: BLE001 — Top-level PAD On-Block-Error safety net
            last_exception_type = "SYSTEM_ERROR"
            last_error_reason = f"Unhandled runtime error: {exc}"

        if attempt < max_retries:
            delay = _compute_backoff_delay(attempt + 1, base_sec, multiplier)
            logger.warning(
                "[Main] [%s] %s on '%s': %s | Retry %d/%d after %.2fs backoff",
                correlation_id,
                last_exception_type,
                file_path.name,
                last_error_reason,
                attempt + 1,
                max_retries,
                delay,
            )
            if delay > 0:
                sleep_fn(delay)

    logger.error(
        "[Handle_Exception] [%s] Exhausted %d retries for '%s'. Routing to exceptions_queue.csv | Reason: %s",
        correlation_id,
        max_retries,
        file_path.name,
        last_error_reason,
    )
    handle_exception(
        queue_path=config.paths.exceptions_path,
        correlation_id=correlation_id,
        source_file=file_path.name,
        exception_type=last_exception_type,
        retry_count=max_retries,
        max_retries=max_retries,
        error_reason=last_error_reason,
        invoice_number=last_record.invoice_number if last_record else None,
        vendor_id=last_record.vendor_id if last_record else None,
    )
    return None


def run_pipeline(
    config: RPAConfig | None = None,
    append: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> RunSummary:
    """Run the end-to-end RPA pipeline mirroring the PAD Main subflow."""
    start_time = time.monotonic()
    active_config = config or init_config()
    logger = setup_logger(active_config.paths.log_path, active_config.log_level, append=append)

    run_timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    batch_prefix = datetime.now(timezone.utc).strftime("%Y%m%d")

    logger.info(
        "[Init_Config] Starting '%s' | Env=%s | InputDir=%s | OutputDir=%s | MaxRetries=%d",
        active_config.solution_name,
        active_config.environment,
        active_config.paths.input_dir,
        active_config.paths.output_dir,
        active_config.retry_policy.max_retries,
    )

    initialize_exception_queue(active_config.paths.exceptions_path, append=append)

    existing_invoice_ids: set[str] = (
        load_existing_invoice_ids(
            active_config.paths.ledger_path,
            active_config.excel_settings.ledger_sheet_name,
        )
        if append
        else set()
    )

    staged_files = _discover_staged_invoices(active_config.paths.input_dir)
    logger.info("[Main] Discovered %d staged invoice file(s) for triage.", len(staged_files))

    approved_entries: list[tuple[str, InvoiceRecord]] = []
    exception_files: list[str] = []

    for index, file_path in enumerate(staged_files, start=1):
        correlation_id = f"CORR-{batch_prefix}-{index:03d}"
        record = _process_single_invoice(
            file_path=file_path,
            correlation_id=correlation_id,
            config=active_config,
            existing_invoice_ids=existing_invoice_ids,
            logger=logger,
            sleep_fn=sleep_fn,
        )
        if record is not None:
            if record.invoice_number:
                existing_invoice_ids.add(record.invoice_number)
            approved_entries.append((correlation_id, record))
        else:
            exception_files.append(file_path.name)

    summary_metrics = {
        "run_timestamp_utc": run_timestamp_utc,
        "total_files": len(staged_files),
        "approved_count": len(approved_entries),
        "exception_count": len(exception_files),
    }

    rows_written = update_excel_ledger(
        approved_entries=approved_entries,
        ledger_path=active_config.paths.ledger_path,
        config=active_config,
        summary_metrics=summary_metrics,
        append=append,
    )
    logger.info(
        "[Update_Excel_Ledger] Wrote %d approved row(s) to '%s'.",
        rows_written,
        active_config.paths.ledger_path,
    )

    duration = round(time.monotonic() - start_time, 3)
    logger.info(
        "[Main] Run completed in %.3fs | Total=%d | Approved=%d | Exceptions=%d",
        duration,
        len(staged_files),
        len(approved_entries),
        len(exception_files),
    )

    # Flush and release file handlers cleanly after batch completes
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
        logger.removeHandler(handler)

    return RunSummary(
        total_files=len(staged_files),
        approved_count=len(approved_entries),
        exception_count=len(exception_files),
        approved_invoice_numbers=[
            rec.invoice_number for _, rec in approved_entries if rec.invoice_number
        ],
        exception_files=exception_files,
        duration_seconds=duration,
        ledger_path=active_config.paths.ledger_path,
        exceptions_path=active_config.paths.exceptions_path,
        log_path=active_config.paths.log_path,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Enterprise Invoice & Email Triage RPA Solution (PAD Subflow Simulation)"
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional path to custom rpa_config.json",
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="Append to existing Excel ledger and CSV exception queue, enabling cross-run duplicate detection",
    )
    args = parser.parse_args()

    cfg = init_config(config_path=args.config)
    run_pipeline(config=cfg, append=args.append)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
