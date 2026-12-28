"""PAD Subflow Simulation: Init_Config.

Loads external JSON configuration (config/rpa_config.json) and applies
environment variable overrides mirroring Power Automate Solution
Environment Variables across DEV / UAT / PROD environments.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PathsConfig:
    """Resolved input and output path settings."""

    input_dir: Path
    output_dir: Path
    ledger_filename: str
    exceptions_filename: str
    log_filename: str

    @property
    def ledger_path(self) -> Path:
        return self.output_dir / self.ledger_filename

    @property
    def exceptions_path(self) -> Path:
        return self.output_dir / self.exceptions_filename

    @property
    def log_path(self) -> Path:
        return self.output_dir / self.log_filename


@dataclass(frozen=True)
class RetryPolicyConfig:
    """Bounded retry and exponential backoff configuration."""

    max_retries: int
    backoff_base_seconds: float
    backoff_multiplier: float


@dataclass(frozen=True)
class ValidationRulesConfig:
    """Deterministic business and schema validation settings."""

    required_fields: list[str]
    vendor_id_pattern: str
    supported_currencies: list[str]
    allowed_tax_rates: list[float]
    amount_tolerance: float
    approved_vendors: dict[str, str]


@dataclass(frozen=True)
class ExcelSettingsConfig:
    """Excel workbook sheet configuration."""

    ledger_sheet_name: str
    summary_sheet_name: str


@dataclass(frozen=True)
class RPAConfig:
    """Top-level configuration object equivalent to PAD %ConfigObj%."""

    solution_name: str
    environment: str
    log_level: str
    paths: PathsConfig
    retry_policy: RetryPolicyConfig
    validation_rules: ValidationRulesConfig
    excel_settings: ExcelSettingsConfig


def _resolve_path(raw_path: str, base_dir: Path) -> Path:
    candidate = Path(raw_path)
    return candidate if candidate.is_absolute() else (base_dir / candidate).resolve()


def _parse_int_env(var_name: str, default: int) -> int:
    raw = os.getenv(var_name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {var_name} must be an integer, got '{raw}'.") from exc


def _parse_float_env(var_name: str, default: float) -> float:
    raw = os.getenv(var_name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {var_name} must be numeric, got '{raw}'.") from exc


def _validate_config_values(config: RPAConfig) -> None:
    if config.retry_policy.max_retries < 0:
        raise ValueError("retry_policy.max_retries must be >= 0.")
    if config.retry_policy.backoff_base_seconds < 0:
        raise ValueError("retry_policy.backoff_base_seconds must be >= 0.")
    if config.retry_policy.backoff_multiplier < 1.0:
        raise ValueError("retry_policy.backoff_multiplier must be >= 1.0.")
    if config.validation_rules.amount_tolerance < 0:
        raise ValueError("validation_rules.amount_tolerance must be >= 0.")
    if not config.validation_rules.approved_vendors:
        raise ValueError("validation_rules.approved_vendors must contain at least one vendor.")


def init_config(config_path: Path | None = None, base_dir: Path | None = None) -> RPAConfig:
    """Load JSON configuration, apply environment overrides, and prepare output dirs."""
    project_root = (base_dir or Path(__file__).resolve().parent.parent).resolve()
    resolved_config_path = (config_path or (project_root / "config" / "rpa_config.json")).resolve()

    if not resolved_config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {resolved_config_path}")

    raw_data: dict[str, Any] = json.loads(resolved_config_path.read_text(encoding="utf-8"))

    paths_raw = raw_data["paths"]
    retry_raw = raw_data["retry_policy"]
    rules_raw = raw_data["validation_rules"]
    excel_raw = raw_data["excel_settings"]

    input_dir = _resolve_path(os.getenv("RPA_INPUT_DIR") or paths_raw["input_dir"], project_root)
    output_dir = _resolve_path(os.getenv("RPA_OUTPUT_DIR") or paths_raw["output_dir"], project_root)

    config = RPAConfig(
        solution_name=str(raw_data.get("solution_name", "Enterprise Invoice & Email Triage RPA Solution")),
        environment=(os.getenv("RPA_ENV") or str(raw_data.get("environment", "DEV"))).upper(),
        log_level=(os.getenv("RPA_LOG_LEVEL") or str(raw_data.get("log_level", "INFO"))).upper(),
        paths=PathsConfig(
            input_dir=input_dir,
            output_dir=output_dir,
            ledger_filename=str(paths_raw["ledger_filename"]),
            exceptions_filename=str(paths_raw["exceptions_filename"]),
            log_filename=str(paths_raw["log_filename"]),
        ),
        retry_policy=RetryPolicyConfig(
            max_retries=_parse_int_env("RPA_MAX_RETRIES", int(retry_raw["max_retries"])),
            backoff_base_seconds=_parse_float_env(
                "RPA_BACKOFF_BASE_SECONDS", float(retry_raw["backoff_base_seconds"])
            ),
            backoff_multiplier=float(retry_raw["backoff_multiplier"]),
        ),
        validation_rules=ValidationRulesConfig(
            required_fields=list(rules_raw["required_fields"]),
            vendor_id_pattern=str(rules_raw["vendor_id_pattern"]),
            supported_currencies=[c.upper() for c in rules_raw["supported_currencies"]],
            allowed_tax_rates=[float(r) for r in rules_raw["allowed_tax_rates"]],
            amount_tolerance=_parse_float_env(
                "RPA_AMOUNT_TOLERANCE", float(rules_raw["amount_tolerance"])
            ),
            approved_vendors=dict(rules_raw["approved_vendors"]),
        ),
        excel_settings=ExcelSettingsConfig(
            ledger_sheet_name=str(excel_raw["ledger_sheet_name"]),
            summary_sheet_name=str(excel_raw["summary_sheet_name"]),
        ),
    )

    _validate_config_values(config)
    config.paths.output_dir.mkdir(parents=True, exist_ok=True)
    return config
