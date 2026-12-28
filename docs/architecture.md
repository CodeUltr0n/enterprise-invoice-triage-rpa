# Solution Design Document: Enterprise Invoice & Email Triage RPA Solution

**Platform Alignment:** Microsoft Power Automate (Cloud Flows + Power Automate for Desktop)  
**Delivery Methodology:** Agile / Scrum + Solution ALM (`DEV` -> `UAT` -> `PROD`)  
**Simulation Parity:** 1-to-1 Python subflow architecture (`src/`)

---

## 1. Business Context & Scope

Accounts Payable (AP) teams receive vendor invoices across shared Outlook mailboxes in heterogeneous formats (PDF attachments and structured email bodies). Manual triage introduces transcription errors, missed duplicate checks, and delayed tax reconciliation.

This solution automates the end-to-end **Email Triage -> Document Extraction -> Schema & Tax Validation -> Ledger Posting -> Exception Queuing** workflow while preserving full auditability via correlation IDs, structured run logs, and an operational exception queue.

### End-to-End Architecture

```mermaid
flowchart LR
    A["Shared AP Mailbox<br/>(Office 365 Outlook)"] -->|"Cloud Trigger:<br/>When a new email arrives (V3)"| B["Cloud Flow:<br/>Filter, Tag & Stage"]
    B -->|"Attachments (.pdf/.txt)"| C["SharePoint / OneDrive<br/>AP_Staging/Inbound"]
    B -->|"Enqueue Metadata +<br/>CorrelationId"| D["Dataverse Work Queue /<br/>Desktop Flow Trigger"]
    D -->|"Unattended / Attended<br/>Machine Group"| E["PAD: Main Subflow"]

    subgraph PAD ["Power Automate Desktop (PAD) Runtime"]
        E --> F["Init_Config<br/>(init_config.py)"]
        E --> G["Extract_Document<br/>(extract_document.py)"]
        E --> H["Validate_Schema<br/>(validate_schema.py)"]
        H -->|Valid| I["Update_Excel_Ledger<br/>(update_ledger.py)"]
        H -->|"Failed After Retries"| J["Handle_Exception<br/>(exception_handler.py)"]
        G -->|"Extraction Error<br/>After Retries"| J
    end

    I --> K["output/invoice_ledger.xlsx<br/>(SharePoint Finance Ledger)"]
    J --> L["output/exceptions_queue.csv<br/>+ Teams/Email Escalation"]
    E --> M["output/rpa_run.log<br/>(Telemetry & Audit Trail)"]
```

---

## 2. Cloud Flow Trigger & Staging Design

In production Microsoft Power Automate, a **Cloud Flow (`CLD-AP-Invoice-Ingestion`)** owns event ingestion, file staging, and desktop orchestration:

1. **Trigger — `When a new email arrives (V3)` (Office 365 Outlook):**
   - Monitors `ap-invoices@enterprise.com` (`Folder: Inbox`).
   - Server-side trigger filter: `Has Attachments = Yes`, `Include Attachments = Yes`, `Importance = Any`.
   - Subject/sender guard condition filters out internal replies (`Re:`, `Fw:`) and marketing noise before consuming Desktop Flow capacity.
2. **Staging — SharePoint Online / OneDrive for Business:**
   - Iterates over email attachments (`Apply to each`), retaining `.pdf` and `.txt` payloads (or extracts email body as `.txt` when inline invoices are used).
   - Generates a deterministic `CorrelationId` (e.g., `CORR-YYYYMMDD-<short-guid>`) and writes the payload to `/Shared Documents/AP_Staging/Inbound/{BatchDate}/`.
   - Prevents direct desktop access to Outlook COM objects, eliminating UI fragility and mailbox lockouts.
3. **Queueing & Desktop Flow Invocation:**
   - Inserts a work item into a **Dataverse Work Queue** (or SharePoint Tracking List) with `CorrelationId`, `StagingPath`, `SenderEmail`, `ReceivedUtc`, and `Status = Queued`.
   - Invokes **`Run a flow built with Power Automate for desktop`** targeting a configured **Machine Group** in **Unattended** mode, passing input variables (`pInputDir`, `pOutputDir`, `pCorrelationBatchId`).
4. **Post-Run Notification & Archiving:**
   - Reads output variables (`vApprovedCount`, `vExceptionCount`, `vRunStatus`) returned by PAD.
   - Moves processed files to `/AP_Staging/Processed` or `/AP_Staging/Exceptions`.
   - Posts a summary Adaptive Card to the AP Operations Teams channel when `vExceptionCount > 0`.

---

## 3. Power Automate Desktop (PAD) Subflow Architecture

Every Python module in `src/` maps 1-to-1 to a modular PAD subflow with explicit input/output contracts and zero monolithic scripting.

| PAD Subflow | Python Module | Responsibility & Key PAD Actions | Primary Inputs / Outputs |
| :--- | :--- | :--- | :--- |
| **`Main`** | `src/main.py` | Entry point, batch loop (`For each`), retry & backoff orchestration, top-level `On block error`, structured run telemetry. | **Out:** `vApprovedCount`, `vExceptionCount`, `vRunStatus` |
| **`Init_Config`** | `src/init_config.py` | `Read text from file` (`rpa_config.json`), `Convert JSON to custom object`, `Get environment variable` overrides, `If folder exists` directory validation. | **Out:** `%ConfigObj%`, `%InputFiles%`, `%ExistingInvoiceIds%` |
| **`Extract_Document`** | `src/extract_document.py` | Extension router (`If` `.pdf` -> `Extract text from PDF` / AI Builder; `.txt` -> `Read text from file`), `Parse text` (RegEx) to populate `%InvoiceRecord%`. | **In:** `%CurrentFile%` <br/> **Out:** `%InvoiceRecord%` |
| **`Validate_Schema`** | `src/validate_schema.py` | Deterministic gate: required fields, `InvoiceDate` format, `VendorID` regex + approved vendor table lookup, currency check, GST/tax calculation, total reconciliation, duplicate `InvoiceNumber` check. | **In:** `%InvoiceRecord%`, `%ConfigObj%`, `%ExistingInvoiceIds%` <br/> **Out:** `%ValidationResult%` |
| **`Update_Excel_Ledger`** | `src/update_ledger.py` | `Launch Excel`, `Get first free column/row from Excel worksheet`, `Write to Excel worksheet`, cell/currency formatting, KPI `Run_Summary` update, `Close Excel` (Save). | **In:** `%ApprovedRecords%`, `%LedgerPath%` <br/> **Out:** `%RowsWritten%` |
| **`Handle_Exception`** | `src/exception_handler.py` | Captures `Get last error` or business validation failure, appends structured audit record (`retry_count`, `error_reason`, `timestamp_utc`, `correlation_id`) to `exceptions_queue.csv`. | **In:** `%FailedItemMeta%`, `%RetryCount%`, `%ErrorReason%` <br/> **Out:** `exceptions_queue.csv` row |

### PAD Variable Naming Convention

To maintain readability across the engineering team:
- **Subflow Input/Output Parameters:** `pInputDir`, `pConfig`, `vValidationStatus`
- **Complex Objects / DataTables:** `%ConfigObj%`, `%InvoiceRecord%`, `%LedgerTable%`
- **Constants / Environment Overrides:** `%MaxRetries%`, `%BackoffBaseSec%`, `%AmountTolerance%`

---

## 4. Attended vs. Unattended Execution Model

| Dimension | Unattended Mode (Production Default) | Attended Mode (UAT / Exception Re-Run) |
| :--- | :--- | :--- |
| **Trigger Mechanism** | Cloud Flow queue trigger on Windows Server / Azure VM Machine Group | Manual user launch or attended desktop shortcut by AP Analyst |
| **Windows Session** | Headless Windows session managed by Power Automate Machine Runtime | Active signed-in user desktop session |
| **Excel & File Handling** | Background COM automation (`Visible = False`); isolated staging paths to avoid user file locks | Visible Excel option for step-through debugging and visual spot checks |
| **Credentials & Secrets** | Azure Key Vault / CyberArk via Dataverse Environment Variables (never stored in flow XML/JSON) | Inherited Azure AD / Microsoft Entra ID user context |
| **Best Fit** | Scheduled or event-driven high-volume invoice ingestion overnight / continuously | Interactive debugging, UAT sign-off, or manual re-processing of corrected exception files |

**Operational Hardening Notes:**
- Always disable Excel screen alerts (`DisplayAlerts = False` equivalent) and terminate orphaned `EXCEL.EXE` handles in `On block error` cleanup blocks during unattended runs.
- Use Machine Groups (active-active VM pool) so Cloud Flow requests automatically queue and load-balance if one bot runner is patching or busy.

---

## 5. Environment Variables & Agile SDLC / ALM

In Power Platform Solutions, environment-specific configurations are externalized from flow logic so the identical **Managed Solution** package promotes cleanly across `DEV -> UAT -> PROD`:

| Environment Variable / Config Key | Simulation Override | DEV Value | PROD Value (Target) |
| :--- | :--- | :--- | :--- |
| `Environment` | `RPA_ENV` | `DEV` | `PROD` |
| `StagingInputDirectory` | `RPA_INPUT_DIR` | `sample_data/` | `\\sharepoint\AP_Staging\Inbound` |
| `LedgerOutputDirectory` | `RPA_OUTPUT_DIR` | `output/` | `\\sharepoint\AP_Finance\Ledgers` |
| `MaxRetryAttempts` | `RPA_MAX_RETRIES` | `3` | `3` |
| `BackoffBaseSeconds` | `RPA_BACKOFF_BASE_SECONDS` | `0.5` | `5.0` |
| `AmountMathTolerance` | `RPA_AMOUNT_TOLERANCE` | `0.02` | `0.01` |

### Agile / SDLC Alignment
- **Modular Subflow Ownership:** Each subflow corresponds to an independent Python module and unit test target, enabling parallel sprint development and clean Git pull requests.
- **Definition of Done (DoD):** Every change to extraction regex or validation rules must pass automated `pytest` regression checks (`tests/test_rpa_pipeline.py`) before solution packaging (`pac solution export --managed`).

---

## 6. Retry Policy & Exponential Backoff Strategy

Enterprise RPA pipelines must distinguish between **transient execution errors** and **deterministic failures**, while ensuring one malformed document never halts the remaining batch ("poison-pill isolation").

### Retry Mechanics
- **Policy Formula:**
  $$\text{delay}_k = \text{backoff\_base\_seconds} \times (\text{backoff\_multiplier})^{k - 1}$$
  With defaults (`max_retries = 3`, `backoff_base_seconds = 0.5`, `backoff_multiplier = 2.0`), retry pauses occur at **0.5s -> 1.0s -> 2.0s** (3 retries total after the initial attempt).
- **PAD Implementation:**
  - Wrap `Extract_Document` and `Validate_Schema` inside a `Loop` (`%RetryCount%` from `0` to `%MaxRetries%`) coupled with an `On block error` handler and `Wait` action using `%BackoffDelay%`.
  - In production PAD, transient system/I/O failures (file lock during SharePoint sync, OCR timeout, Excel COM busy) execute exponential backoff; deterministic business-rule failures (e.g., total mismatch) can either short-circuit directly to `Handle_Exception` or execute bounded re-extraction verification (as demonstrated in this prototype to prove end-to-end retry + dead-letter routing on malformed invoices).
- **Dead-Letter Exception Queue (`output/exceptions_queue.csv`):**
  - After exhausting `max_retries`, `Handle_Exception` writes an immutable queue row containing `correlation_id`, `timestamp_utc`, `source_file`, `invoice_number`, `vendor_id`, `exception_type`, `retry_count`, `max_retries`, `error_reason`, and `queue_status = PENDING_MANUAL_REVIEW`.
  - Execution immediately continues to the next invoice in the batch.
