"""PAD Subflow Simulation: Handle_Exception.

Captures failed extraction or schema validation items after retry exhaustion
and logs structured audit entries to output/exceptions_queue.csv for AP
operations manual review and Teams/Email escalation.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EXCEPTION_HEADERS: list[str] = [
    "correlation_id",
    "timestamp_utc",
    "source_file",
    "invoice_number",
    "vendor_id",
    "exception_type",
    "retry_count",
    "max_retries",
    "error_reason",
    "queue_status",
]


def initialize_exception_queue(queue_path: Path, append: bool = False) -> None:
    """Ensure exceptions_queue.csv exists with canonical headers."""
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    if append and queue_path.exists() and queue_path.stat().st_size > 0:
        return

    with queue_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXCEPTION_HEADERS)
        writer.writeheader()


def handle_exception(
    queue_path: Path,
    correlation_id: str,
    source_file: str,
    exception_type: str,
    retry_count: int,
    max_retries: int,
    error_reason: str,
    invoice_number: str | None = None,
    vendor_id: str | None = None,
) -> dict[str, Any]:
    """Append a structured failed-item record to exceptions_queue.csv."""
    if not queue_path.exists() or queue_path.stat().st_size == 0:
        initialize_exception_queue(queue_path, append=False)

    entry: dict[str, Any] = {
        "correlation_id": correlation_id,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_file": source_file,
        "invoice_number": invoice_number or "UNKNOWN",
        "vendor_id": vendor_id or "UNKNOWN",
        "exception_type": exception_type,
        "retry_count": retry_count,
        "max_retries": max_retries,
        "error_reason": error_reason,
        "queue_status": "PENDING_MANUAL_REVIEW",
    }

    with queue_path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXCEPTION_HEADERS)
        writer.writerow(entry)

    return entry
