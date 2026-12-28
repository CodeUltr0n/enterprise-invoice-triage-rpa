# Enterprise Invoice & Email Triage RPA Solution

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Power Automate](https://img.shields.io/badge/Microsoft_Power_Automate-Cloud_%2B_Desktop-0066FF?logo=microsoft&logoColor=white)
![Pytest](https://img.shields.io/badge/Tests-5%2F5_Passing-2EA44F?logo=pytest&logoColor=white)
![Methodology](https://img.shields.io/badge/Delivery-Agile_%2F_SDLC-6F42C1)

An enterprise-grade prototype demonstrating an Accounts Payable (AP) email triage and invoice processing automation aligned with **Microsoft Power Automate (Cloud Flows + Power Automate for Desktop)** and **Agile / SDLC** engineering standards.

---

## End-to-End Architecture Diagram

```mermaid
flowchart LR
    A["Shared AP Mailbox (Outlook)"] -->|"Cloud Trigger (V3)"| B["Power Automate Cloud Flow"]
    B -->|"Stage Attachments (.pdf / .txt)"| C["SharePoint / OneDrive Inbound"]
    B -->|"Enqueue Metadata + CorrelationId"| D["Dataverse Work Queue"]
    D -->|"Unattended Machine Group"| E["PAD Main Subflow"]

    subgraph PAD["Power Automate Desktop (1-to-1 Python Simulation)"]
        E --> F["Init_Config (init_config.py)"]
        E --> G["Extract_Document (extract_document.py)"]
        G --> H["Validate_Schema (validate_schema.py)"]
        H -->|Valid| I["Update_Excel_Ledger (update_ledger.py)"]
        H -->|"Failed After Retries"| J["Handle_Exception (exception_handler.py)"]
        G -->|"Extraction Error After Retries"| J
    end

    I --> K["output/invoice_ledger.xlsx"]
    J --> L["output/exceptions_queue.csv"]
    E --> M["output/rpa_run.log"]
```

---

## Subflow Execution & Retry Sequence

```mermaid
sequenceDiagram
    autonumber
    participant Main as Main (main.py)
    participant Init as Init_Config
    participant Extract as Extract_Document
    participant Validate as Validate_Schema
    participant Retry as Exponential Backoff
    participant Ledger as Update_Excel_Ledger
    participant ExQ as Handle_Exception

    Main->>Init: Load rpa_config.json + Env Vars
    Init-->>Main: Return ConfigObj and Directories
    loop For each staged invoice in sample_data/
        Main->>Extract: Extract text and fields (.pdf / .txt)
        Extract-->>Main: Return InvoiceRecord
        Main->>Validate: Check schema, vendor master, tax math, duplicates
        alt Validation Passes
            Validate-->>Main: Valid = True
        else Validation or Extraction Fails
            Validate-->>Main: Valid = False (Error Reason)
            loop Up to max_retries = 3 (0.5s -> 1.0s -> 2.0s)
                Main->>Retry: Backoff wait and re-attempt
            end
            Main->>ExQ: Route failed item to exceptions_queue.csv
        end
    end
    Main->>Ledger: Write approved rows + Run_Summary KPIs
    Ledger-->>Main: Save invoice_ledger.xlsx
```

---

## Power Automate Cloud & Desktop Mapping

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

## Sample Output Sheets Preview

Running `python src/main.py` against `sample_data/` processes **5 vendor invoices** (4 valid, 1 total-mismatch anomaly) and generates three output artifacts:

### 1. Excel Workbook — `Invoice_Ledger` Sheet ([output/invoice_ledger.xlsx](output/invoice_ledger.xlsx))

| Correlation ID | Invoice Number | Invoice Date | PO Number | Vendor ID | Vendor Name | Currency | Subtotal | Tax Rate | Tax Amount | Total Amount | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: | :---: |
| `CORR-20261228-001` | `INV-2026-1001` | `2026-12-15` | `PO-88401` | `VND-1001` | Acme Cloud Infrastructure Pvt Ltd | USD | `4,500.00` | `18.0%` | `810.00` | `5,310.00` | `APPROVED` |
| `CORR-20261228-002` | `INV-2026-1002` | `2026-12-16` | `PO-88412` | `VND-1002` | Northstar Logistics Corp | USD | `1,850.00` | `18.0%` | `333.00` | `2,183.00` | `APPROVED` |
| `CORR-20261228-003` | `INV-2026-1003` | `2026-12-18` | `PO-88419` | `VND-1003` | Apex Office Supply Co | USD | `920.00` | `18.0%` | `165.60` | `1,085.60` | `APPROVED` |
| `CORR-20261228-004` | `INV-2026-1004` | `2026-12-20` | `PO-88435` | `VND-1004` | Vertex Consulting Group | USD | `6,200.00` | `18.0%` | `1,116.00` | `7,316.00` | `APPROVED` |

### 2. Excel Workbook — `Run_Summary` KPI Sheet ([output/invoice_ledger.xlsx](output/invoice_ledger.xlsx))

| Metric | Value | Excel Formula / Source |
| :--- | ---: | :--- |
| Execution Environment | `DEV` | `RPAConfig.environment` |
| Batch Documents Scanned | `5` | `sample_data/*.pdf, *.txt` |
| Batch Approved Count | `4` | Validated batch records |
| Batch Exceptions Routed | `1` | Dead-lettered to CSV queue |
| Ledger Cumulative Approved Rows | `4` | `=COUNTA('Invoice_Ledger'!C2:C5)` |
| Ledger Total Subtotal | `USD 13,470.00` | `=SUM('Invoice_Ledger'!J2:J5)` |
| Ledger Total GST / Tax | `USD 2,424.60` | `=SUM('Invoice_Ledger'!L2:L5)` |
| **Ledger Grand Total** | **`USD 15,894.60`** | `=SUM('Invoice_Ledger'!M2:M5)` |

### 3. Dead-Letter Queue — [output/exceptions_queue.csv](output/exceptions_queue.csv)

| Correlation ID | Source File | Invoice Number | Vendor ID | Exception Type | Retries | Error Reason | Queue Status |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- | :---: |
| `CORR-20261228-005` | `INV-2026-1005_OrionHardware.pdf` | `INV-2026-1005` | `VND-1005` | `VALIDATION_ERROR` | `3 / 3` | `Total mismatch: extracted 2950.00, expected 2832.00 (subtotal 2400.00 + tax 432.00)` | `PENDING_MANUAL_REVIEW` |

<details>
<summary><strong>4. Sample Audit Trail — output/rpa_run.log</strong> (click to expand)</summary>

```text
2026-12-28 18:31:56,645 | INFO     | [Init_Config] Starting 'Enterprise Invoice & Email Triage RPA Solution' | Env=DEV | MaxRetries=3
2026-12-28 18:31:56,645 | INFO     | [Main] Discovered 5 staged invoice file(s) for triage.
2026-12-28 18:31:56,658 | INFO     | [Validate_Schema] [CORR-20261228-001] PASS: INV-2026-1001 (USD 5310.00)
2026-12-28 18:31:56,660 | INFO     | [Validate_Schema] [CORR-20261228-002] PASS: INV-2026-1002 (USD 2183.00)
2026-12-28 18:31:56,661 | INFO     | [Validate_Schema] [CORR-20261228-003] PASS: INV-2026-1003 (USD 1085.60)
2026-12-28 18:31:56,661 | INFO     | [Validate_Schema] [CORR-20261228-004] PASS: INV-2026-1004 (USD 7316.00)
2026-12-28 18:31:56,663 | WARNING  | [Main] [CORR-20261228-005] VALIDATION_ERROR on 'INV-2026-1005_OrionHardware.pdf': Total mismatch... | Retry 1/3 after 0.50s backoff
2026-12-28 18:31:57,182 | WARNING  | [Main] [CORR-20261228-005] VALIDATION_ERROR on 'INV-2026-1005_OrionHardware.pdf': Total mismatch... | Retry 2/3 after 1.00s backoff
2026-12-28 18:31:58,191 | WARNING  | [Main] [CORR-20261228-005] VALIDATION_ERROR on 'INV-2026-1005_OrionHardware.pdf': Total mismatch... | Retry 3/3 after 2.00s backoff
2026-12-28 18:32:00,211 | ERROR    | [Handle_Exception] [CORR-20261228-005] Exhausted 3 retries for 'INV-2026-1005_OrionHardware.pdf'. Routing to exceptions_queue.csv
2026-12-28 18:32:00,235 | INFO     | [Update_Excel_Ledger] Wrote 4 approved row(s) to 'output/invoice_ledger.xlsx'.
2026-12-28 18:32:00,235 | INFO     | [Main] Run completed in 3.591s | Total=5 | Approved=4 | Exceptions=1
```

</details>

---

## Project Structure

```text
.
├── config/
│   └── rpa_config.json                  # Externalized config & approved vendor master
├── docs/
│   └── architecture.md                  # Solution Design Document (Cloud + PAD + ALM)
├── sample_data/
│   ├── INV-2026-1001_AcmeCloud.pdf      # Valid PDF invoice (USD 5,310.00)
│   ├── INV-2026-1002_NorthstarLogistics.pdf # Valid PDF invoice (USD 2,183.00)
│   ├── INV-2026-1003_ApexOfficeSupply.txt   # Valid text invoice (USD 1,085.60)
│   ├── INV-2026-1004_VertexConsulting.txt   # Valid text invoice (USD 7,316.00)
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

## 5 Interview Talking Points (Microsoft RPA & Agile Delivery)

1. **Modular Subflows over Monolithic Scripts:** Separating `Main`, `Init_Config`, `Extract_Document`, `Validate_Schema`, `Update_Excel_Ledger`, and `Handle_Exception` mirrors Power Automate Desktop best practices—enabling isolated debugging, parallel sprint ownership across developers, and clear separation of orchestration vs. business rules.
2. **Poison-Pill Isolation via Exception Queues:** A single malformed invoice (`INV-2026-1005`) never aborts the batch. After exhausting retries, `Handle_Exception` writes full diagnostic context (`correlation_id`, `retry_count`, `error_reason`, `queue_status`) to `exceptions_queue.csv` so AP analysts can resolve discrepancies without blocking valid payments.
3. **Bounded Retries with Exponential Backoff:** Transient extraction or I/O glitches are absorbed via configurable `max_retries` and exponential wait intervals (`0.5s -> 1.0s -> 2.0s`), preventing tight failure loops, protecting downstream SharePoint/Excel locks, and leaving a clean audit trail in `rpa_run.log`.
4. **Externalized Config & Variable Passing:** Zero hardcoded paths, tax rules, or credentials exist inside flow logic. `Init_Config` binds `rpa_config.json` + environment variables (`%ConfigObj%`), and each subflow communicates through strict input/output data contracts (`%InvoiceRecord%`, `%ValidationResult%`), supporting seamless `DEV -> UAT -> PROD` ALM promotion.
5. **SDLC & Automated Regression Verification:** Every extraction pattern and validation rule (tax math, vendor master check, duplicate detection, exception routing) is guarded by automated `pytest` tests, mirroring a CI/CD Definition of Done prior to Power Platform Managed Solution deployment.
