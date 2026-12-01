# Architecture

LedgerFlow uses FastAPI for HTTP contracts, Pydantic v2 for validation and SQLite for durable state. The default `DeterministicProvider` implements the async `ModelProvider` protocol. It takes a redacted ticket and prior tool observations, then proposes a structured action. There is no network adapter or credential configuration.

## Run lifecycle

1. Ingestion validates the ticket and UUID request ID. The store masks recognizable email addresses, US phone numbers, SSNs and card-like strings before persisting the ticket.
2. The runner checks mandatory review and policy rules before it calls the provider. Chargebacks and suspected compromises require human review. Recognized policy overrides and instructions to execute financial actions are blocked.
3. The provider proposes one tool call or routing decision per step. The runner accepts at most four decisions within a shared one-second deadline by default. It validates the action and tool arguments, enforces account scope, rejects repeated normalized calls and hands off on failures or missing data. An asynchronous provider must cooperate with cancellation. The built-in tools are synchronous, bounded in-memory lookups. The runner checks the clock after each lookup.
4. A routing decision needs confidence of at least 0.8. Account and billing routes also need successful account and, for billing, invoice observations from the same run. The handoff tool produces a local queue intent. Policy and error paths can create the intent directly, including when the provider has timed out.
5. The store commits the decision, tool trace and any human queue entry in one transaction. The trace uses tool names, statuses, step numbers and origins. It omits arguments, observations, exception text and raw model output. A trace status of `requested` records a handoff intent. A successful triage response means SQLite committed the intent to the queue.

| Registered tool | Arguments | Effect |
| --- | --- | --- |
| `check_account_status` | `account_ref` | Read fixture account status |
| `lookup_invoice` | `account_ref`, `invoice_ref` | Read a fixture invoice under that account |
| `create_escalation_ticket` | Empty object | Request local human review |

The account reference on the ticket acts as the scope for tool authorization in this demo. There are no refund, payment, account update or external write capabilities. The rules cover tested English patterns, including common incident variants and selected financial commands with modifiers, US dollar amounts or line breaks. They use token patterns and can escalate a harmless inquiry with the same wording. For verbs such as issue, process and send, the rule checks up to four intervening words or amount expressions. Longer or punctuated phrases can miss the gate. The redactor covers common US formats and card-like digit sequences in the tested groupings, including numbers adjacent to letters. Ambiguous digit sequences can merge into one marker or include a nearby number. Collisions between US phone, SSN and unusual card grouping can leave partial digits. International phone numbers, names and street addresses are outside the redaction coverage. Use synthetic data and loopback. The offline OpenAPI JSON is available without a browser CDN.

## Storage and replay

`src/storage/sqlite.py` migrates a new database to `PRAGMA user_version = 1` in a write transaction and rejects unknown schema versions. Each connection enables foreign keys. The four tables are `tickets`, `agent_runs`, `tool_calls` and `handoff_queue`. SQL statements bind values as parameters.

Request IDs are unique per write endpoint. Ticket requests compare the canonical redacted payload, so values that differ only in a masked field count as the same input. Triage compares the ticket ID. Concurrent duplicate calls can rerun the pure provider and fixture reads before either writer commits. The serialized write transaction rechecks the key and commits at most one run, one ordered trace and one queue entry per request ID.

Replay reads the immutable saved ticket and runs it through the current provider and fixtures. It compares route, reason and ordered tool metadata with the saved outcome. The queue stays untouched. Changes to the provider, fixtures or policy can produce a mismatch.
