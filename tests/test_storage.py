import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest

from src.agent.contracts import Outcome, Ticket, ToolEvent
from src.storage.sqlite import Store

TICKET = Ticket(account_ref="A-101", subject="Support", body="Please help.")
OUTCOME = Outcome(route="human", reason="low_confidence", tools=(
    ToolEvent(step=1, origin="guardrail", tool="create_escalation_ticket", status="requested"),
))


def test_schema_and_records_persist(tmp_path):
    path = tmp_path / "test.sqlite3"
    store = Store(path)
    ticket_id = store.put_ticket(str(uuid4()), TICKET)
    run_id = store.save_run(str(uuid4()), ticket_id, OUTCOME)

    reopened = Store(path)
    assert reopened.ticket(ticket_id) == TICKET
    assert reopened.trace(run_id) == (ticket_id, OUTCOME)
    assert reopened.handoffs(0, 1)[0]["run_id"] == run_id
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert tables == {"tickets", "agent_runs", "tool_calls", "handoff_queue"}


def test_parameterized_payload_and_pii_redaction(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    body = "O'Brien'); DROP TABLE tickets; contacts a@b.co, 202-555-0107, 4111 1111 1111 1111 and 000-12-3456."
    ticket = Ticket(account_ref="A-101", subject="Synthetic input", body=body)
    ticket_id = store.put_ticket(str(uuid4()), ticket)
    saved = store.ticket(ticket_id)
    assert saved.body == "O'Brien'); DROP TABLE tickets; contacts [mail], [phone], [card] and [ssn]."
    assert store.ticket(TICKET.body) is None


def test_concurrent_retries_commit_only_one_ticket_and_run(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    ticket_key, run_key = str(uuid4()), str(uuid4())

    def retry(_index):
        ticket_id = store.put_ticket(ticket_key, TICKET)
        return store.save_run(run_key, ticket_id, OUTCOME)

    with ThreadPoolExecutor(max_workers=8) as pool:
        run_ids = set(pool.map(retry, range(16)))
    assert len(run_ids) == 1
    assert len(store.handoffs(0, 10)) == 1
    with closing(sqlite3.connect(store.path)) as db:
        for table in ("tickets", "agent_runs", "tool_calls"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (1,)


def test_failed_transaction_leaves_no_partial_run_or_trace(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    ticket_id = store.put_ticket(str(uuid4()), TICKET)
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("""CREATE TRIGGER fail_handoff BEFORE INSERT ON handoff_queue
                      BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END""")
    request_id = str(uuid4())
    with pytest.raises(sqlite3.IntegrityError):
        store.save_run(request_id, ticket_id, OUTCOME)
    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM agent_runs").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM tool_calls").fetchone() == (0,)
        db.execute("DROP TRIGGER fail_handoff")
    store.save_run(request_id, ticket_id, OUTCOME)
    assert len(store.handoffs(0, 10)) == 1
