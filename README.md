# LeaseInvoiceApprovalBot

Automation that cross-checks lease invoices waiting in a case management system against an SAP report and approves, case by case, only the invoices that match. Invoices that do not match are reported for manual review.

Author: Miguel Angel Gonzalez Higuita

> This is a sanitized portfolio version of an internal automation I built at work. Company names, endpoints, credentials and data were replaced with placeholders, so it will not run against the original systems as-is.

## What it does

- Exports the pending-invoices inbox from the case management system.
- Exports the matching open-items report from SAP (transaction FAGLL03H) through SAP GUI scripting.
- Matches both sources by purchase order, supplier tax ID and amount (with a tolerance), using a supplier master workbook for tax-ID aliases.
- Approves the matching cases: ticks the pending checklist items and approves the activity.
- Writes an Excel report (sheets SAP, CASE, NOVEDADES, CRUCE) and sends it by Outlook with a summary.

## How it works

- **Login with reCAPTCHA**: Selenium with undetected-chromedriver logs in, a floating alert asks for help only if the image challenge appears, and the session cookies are copied to a `requests` session.
- **HTTP replication**: after login the browser is closed; inbox export, checklist marking and approval are plain HTTP calls replicated from the web app's own requests, with session health checks and a single automatic re-login.
- **SAP GUI scripting**: `win32com` drives SAP Logon and exports the report to Excel.
- **Matching**: pandas merge by purchase order; the best SAP row is kept per order.
- **Operations**: step decorator with timing and status, rotating cleanup of logs, resilient file logging with a local fallback, Outlook mail with an HTML summary through COM.

## Tech stack

Python, Selenium, undetected-chromedriver, requests, pandas, openpyxl, pywin32 (SAP GUI scripting and Outlook), psutil, tkinter.

## Project structure

```
LeaseInvoiceApprovalBot/
├── src/
│   └── main.py
├── input/            (runtime: CASE, SAP, MAPPING workbooks)
├── output/           (runtime: report)
├── logs/             (runtime)
├── requirements.txt
└── .env.example
```

## Setup

Windows with SAP GUI (scripting enabled), Chrome and desktop Outlook.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Set the variables from `.env.example` in your environment (the script reads them with `os.getenv`; it does not load the `.env` file by itself). Place the supplier master workbook in `input/MAPPING/` with sheet `2026` and columns `NIT` and `NIT MANDANTE`.

## Usage

```powershell
python src\main.py
```

Behavior is controlled by constants at the top of `src/main.py` (`DESCARGAR_SAP`, `DESCARGAR_CASE`, `AUTORIZAR_FACTURAS`, `ENVIAR_CORREO`, mail recipients). Set `AUTORIZAR_FACTURAS = False` to run only the matching and report.
