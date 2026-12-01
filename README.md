# LedgerFlow Support Desk

LedgerFlow is a fictional B2B support desk. It routes invoice, account and technical tickets, and queues ambiguous or sensitive cases for human review. It runs offline after installation and uses only synthetic accounts and tickets.

A billing run checks the account, looks up the invoice and stores an ordered trace. A chargeback report goes straight to the human queue. Replaying a run compares what the current agent would do with the saved decision and tool sequence.

## Ticket flow

```mermaid
flowchart LR
    Ingest["POST /tickets"] --> Redact["Mask PII"]
    Redact --> Ticket["SQLite: redacted ticket"]
    Ticket --> Triage["POST /triage"]
    Triage --> Agent["Bounded agent loop and tools"]
    Agent --> Trace["SQLite: run and tool trace"]
    Agent -->|Human review| Queue["SQLite: handoff queue"]
    Trace --> Replay["Read trace or replay"]
    Queue --> Handoffs["GET /handoffs"]
```

Replay reads the saved ticket and compares a fresh run with the saved trace. It leaves SQLite unchanged.

## Run locally

From the project root on Windows PowerShell, with Python 3.14 installed:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn src.app.api:create_app --factory --host 127.0.0.1
```

Read the [OpenAPI schema](http://127.0.0.1:8000/openapi.json), or run this in a second PowerShell window:

```powershell
$base = 'http://127.0.0.1:8000'
$inputTicket = @{
    request_id = [guid]::NewGuid().ToString()
    account_ref = 'A-101'
    subject = 'Invoice status'
    body = 'Has invoice INV-1001 been paid?'
}
$ticket = Invoke-RestMethod -Method Post -Uri "$base/tickets" -ContentType 'application/json' -Body ($inputTicket | ConvertTo-Json)
$runRequest = @{ request_id = [guid]::NewGuid().ToString(); ticket_id = $ticket.ticket_id }
$run = Invoke-RestMethod -Method Post -Uri "$base/triage" -ContentType 'application/json' -Body ($runRequest | ConvertTo-Json)
Invoke-RestMethod -Uri "$base/runs/$($run.run_id)" | ConvertTo-Json -Depth 8
Invoke-RestMethod -Method Post -Uri "$base/runs/$($run.run_id)/replay"
```

The expected route is `billing`, with `check_account_status` and `lookup_invoice` in that order. To see a handoff, repeat the example with fresh request IDs and the body `We received a chargeback.`, then call `GET /handoffs`.

| Method and path | Result |
| --- | --- |
| `POST /tickets` | Store a redacted ticket and return its ID |
| `GET /tickets/{ticket_id}` | Read the redacted ticket, including context for human review |
| `POST /triage` | Run the agent and return the saved trace |
| `GET /runs/{run_id}` | Retrieve a saved trace |
| `POST /runs/{run_id}/replay` | Rerun the saved ticket and compare the outcome without writing to SQLite |
| `GET /handoffs?after=0&limit=50` | List the human queue in sequence order |

Both write endpoints take a UUID `request_id`. Reuse the same request ID with the same input on retry. Reusing an ID for a different redacted ticket or a different triage ticket ID returns HTTP 409.

## Verify

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m evals.run_evals
```

The harness returns a nonzero exit status for any mismatch. See the [evaluation report](docs/EVAL_REPORT.md), [architecture](docs/ARCHITECTURE.md) and [handover](docs/HANDOVER.md). Run this demo on loopback with synthetic data. The API has no authentication.
