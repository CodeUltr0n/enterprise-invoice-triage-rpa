# Enterprise Invoice & Email Triage RPA Solution

An enterprise-grade prototype demonstrating an Accounts Payable (AP) email triage and invoice processing automation aligned with **Microsoft Power Automate (Cloud Flows + Power Automate for Desktop)** and **Agile / SDLC** engineering standards.

---

## Architecture Overview: Power Automate Cloud & Desktop Mapping

In production, a **Power Automate Cloud Flow** triggers on incoming vendor emails (`When a new email arrives (V3)`), stages `.pdf` / `.txt` attachments to **SharePoint / OneDrive**, and invokes a **Power Automate for Desktop (PAD)** Machine Group via a Dataverse work queue.

Every module in `src/` mirrors a modular PAD subflow **1-to-1**:

| PAD Subflow / Layer | Python Module | Core Responsibility |
| :--- | :--- | :--- |
| **Cloud Trigger + Staging** | `docs/architecture.md` | Outlook mailbox filtering, attachment validation, SharePoint staging, correlation ID tagging, Dataverse queue handoff |
| **`Main`** | `src/main.py` | End-to-end orchestration, batch iteration, bounded exponential-backoff retry loop, structured audit logging (`output/rpa_run.log`) |
| **`Init_Config`** | `src/init_config.py` | Loads `config/rpa_config.json` and overlays OS/Dataverse environment variables (`RPA_ENV`, `RPA_MAX_RETRIES`, etc.) |
| **`Extract_Document`** | `src/extract_document.py` | Extracts text from `.pdf` (`pypdf`) and `.txt` invoices; parses structured invoice metadata and amounts via RegEx |
| **`Validate_Schema`** | `src/validate_schema.py` | Enforces required fields, ISO dates, `VND-XXXX` format, approved vendor master lookup, GST/tax math, total reconciliation, and duplicate checks |
| **`Update_Excel_Ledger`** | `src/update_ledger.py` | Writes approved rows to `output/invoice_ledger.xlsx` (`Invoice_Ledger` + KPI `Run_Summary` tabs) with styling and Excel formulas |
| **`Handle_Exception`** | `src/exception_handler.py` | Dead-letters failed invoices after retry exhaustion to `output/exceptions_queue.csv` for AP Operations review |

For full Cloud Flow trigger details, Attended vs. Unattended deployment notes, Environment Variables, and retry/backoff policy, see [docs/architecture.md](docs/architecture.md).

---

## Project Structure

```text
.
├── config/
│   └── rpa_config.json                  # Externalized config & approved vendor master
├── docs/
│   └── architecture.md                  # Solution Design Document (Cloud + PAD + ALM)
├── sample_data/
│   ├── INV-2026-1001_AcmeCloud.pdf      # Valid PDF invoice ($5,310.00)
│   ├── INV-2026-1002_NorthstarLogistics.pdf # Valid PDF invoice ($2,183.00)
│   ├── INV-2026-1003_ApexOfficeSupply.txt   # Valid text invoice ($1,085.60)
│   ├── INV-2026-1004_VertexConsulting.txt   # Valid text invoice ($7,316.00)
│   └── INV-2026-1005_OrionHardware.pdf      # Invalid PDF (total mismatch -> retry + queue)
├── src/
│   ├── __init__.py
│   ├── init_config.py                   # PAD: Init_Config
│   ├── extract_document.py              # PAD: Extract_Document
│   ├── validate_schema.py               # PAD: Validate_Schema
│   ├── update_ledger.py                 # PAD: Update_Excel_Ledger
│   ├── exception_handler.py             # PAD: Handle_Exception
│   └── main.py                          # PAD: Main
├── tests/
│   └── test_rpa_pipeline.py             # pytest suite (5 automated verification tests)
├── output/                              # Generated at runtime (xlsx, csv, log)
├── .env.example
├── pyproject.toml
├── requirements.txt
└── README.md
```

---

## Setup & Execution

### 1. Environment Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Run the RPA Pipeline

```bash
python src/main.py
```

Optional incremental mode (appends to existing ledger and rejects cross-run duplicate invoice numbers):

```bash
python src/main.py --append
```

### 3. Run Automated Tests

```bash
pytest
```

---

## Sample Run Output Summary

Running `python src/main.py` against `sample_data/` processes **5 vendor invoices**:

- **`output/invoice_ledger.xlsx`** (`Invoice_Ledger` + `Run_Summary` tabs):
  - Writes **4 approved invoices** (`INV-2026-1001` through `INV-2026-1004`) totaling **$13,470.00 subtotal + $2,424.60 GST/tax = $15,894.60 grand total**.
- **`output/exceptions_queue.csv`**:
  - Routes **1 failed invoice** (`INV-2026-1005_OrionHardware.pdf`) after **3 exponential-backoff retries** (`0.5s -> 1.0s -> 2.0s`) with reason: `Total mismatch: extracted 2950.00, expected 2832.00 (subtotal 2400.00 + tax 432.00)` and status `PENDING_MANUAL_REVIEW`.
- **`output/rpa_run.log`**:
  - Captures timestamped, correlation-ID-tagged execution logs across every subflow (`[Init_Config]`, `[Extract_Document]`, `[Validate_Schema]`, `[Handle_Exception]`, `[Update_Excel_Ledger]`).

---

## 5 Interview Talking Points (Microsoft RPA & Agile Delivery)

1. **Modular Subflows over Monolithic Scripts:** Separating `Main`, `Init_Config`, `Extract_Document`, `Validate_Schema`, `Update_Excel_Ledger`, and `Handle_Exception` mirrors Power Automate Desktop best practices—enabling isolated debugging, parallel sprint ownership across developers, and clear separation of orchestration vs. business rules.
2. **Poison-Pill Isolation via Exception Queues:** A single malformed invoice (`INV-2026-1005`) never aborts the batch. After exhausting retries, `Handle_Exception` writes full diagnostic context (`correlation_id`, `retry_count`, `error_reason`, `queue_status`) to `exceptions_queue.csv` so AP analysts can resolve discrepancies without blocking valid payments.
3. **Bounded Retries with Exponential Backoff:** Transient extraction or I/O glitches are absorbed via configurable `max_retries` and exponential wait intervals (`0.5s -> 1.0s -> 2.0s`), preventing tight failure loops, protecting downstream SharePoint/Excel locks, and leaving a clean audit trail in `rpa_run.log`.
4. **Externalized Config & Variable Passing:** Zero hardcoded paths, tax rules, or credentials exist inside flow logic. `Init_Config` binds `rpa_config.json` + environment variables (`%ConfigObj%`), and each subflow communicates through strict input/output data contracts (`%InvoiceRecord%`, `%ValidationResult%`), supporting seamless `DEV -> UAT -> PROD` ALM promotion.
5. **SDLC & Automated Regression Verification:** Every extraction pattern and validation rule (tax math, vendor master check, duplicate detection, exception routing) is guarded by automated `pytest` tests, mirroring a CI/CD Definition of Done prior to Power Platform Managed Solution deployment.
