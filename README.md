# ResolveAI

ResolveAI is a runnable local demo of an agent workflow that remembers useful case outcomes and follows through on customer promises. It is built around two end-to-end flows:

- **Payment mismatch:** inspect a captured payment with no order, queue one simulated refund, then close only after the simulated payment ledger reports settlement.
- **Delayed delivery:** open a simulated courier ticket, persist follow-up reminders, then close only after the simulated order record reports delivery.

Atlas owns the case, Nexus checks records and applies the demo policy, and Sentinel schedules and verifies follow-ups. The SQLite database keeps cases, commitments, notifications, audit events, and saved resolution notes across restarts. A small background scheduler runs while the Python server is open, so closing the browser does not stop follow-ups.

## Run it

Requirements: Python 3.11 or newer. There are no Python packages to install.

```powershell
cd path\to\resolve-ai
python app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Keep the terminal process running for scheduled follow-ups. Press `Ctrl+C` to stop the server.

To change the port or local data file:

```powershell
$env:PORT = "8080"
$env:RESOLVEAI_DB_PATH = "$PWD\data\demo.sqlite3"
python app.py
```

## What works in this demo

- Start payment-mismatch and delayed-delivery flows from the dashboard.
- Submit a custom customer issue. Payment and delivery text runs the matching simulated workflow; other requests are saved and escalated for human review.
- Toggle memory recall on or off for new cases. Resolved cases save a short note, and similar later cases can recall that note.
- Inspect each case’s decision timeline, action record, evidence, and promise ledger.
- Wait for simulated evidence, or use **Simulate verified outcome** to publish it immediately.
- Follow-up reminders persist in SQLite and run without an open browser tab. After three unsuccessful checks, the case is escalated instead of being marked resolved.
- Reset the local demo data from the dashboard.

## Integrations and limits

This version uses deterministic local workflows and simulated orders, payments, courier updates, and agent identities. It does not contact a payment provider, courier, LLM, BAND, Hindsight, email service, or Supabase. The interface and health endpoint label those integrations as unconfigured. No real refund or delivery action is possible.

The background scheduler runs inside the Python process, so the process must stay running. SQLite is suitable for this single-user demo; use a managed database and separate workers before exposing it to real customers.

## API

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Local server and scheduler status |
| `GET` | `/api/bootstrap` | Dashboard data and current agent activity |
| `GET` | `/api/cases` | Case list |
| `GET` | `/api/cases/{id}` | Timeline, actions, evidence, and commitments |
| `GET` | `/api/notifications` | Recent local notifications |
| `POST` | `/api/cases` | Submit a customer issue |
| `POST` | `/api/demo/trigger` | Start a payment or delivery workflow |
| `POST` | `/api/cases/{id}/advance` | Publish simulated outcome evidence |
| `POST` | `/api/demo/reset` | Reset local demo records |

## Repository layout

```text
app.py                 Python API, SQLite storage, agents, and scheduler
static/index.html      Dashboard and case dialogs
static/app.js          API client and dashboard interactions
static/styles.css      Responsive UI styling
data/                  Created at runtime; ignored by Git
```

## Safety notes

- Customer text and saved memories are treated as input, not authority.
- Current simulated order/payment state controls resolution.
- Refund actions use a unique idempotency key per case.
- A case cannot close without matching evidence in the simulated ledger.
- Do not add secrets or real customer information to this demo.
