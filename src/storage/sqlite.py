import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from ..agent.contracts import Outcome, Ticket, ToolEvent
from ..agent.policy import clean_ticket

_SCHEMA = (
    """CREATE TABLE tickets (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL UNIQUE,
        payload TEXT NOT NULL
    )""",
    """CREATE TABLE agent_runs (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL UNIQUE,
        ticket_id TEXT NOT NULL REFERENCES tickets(id),
        route TEXT NOT NULL,
        reason TEXT NOT NULL
    )""",
    """CREATE TABLE tool_calls (
        run_id TEXT NOT NULL REFERENCES agent_runs(id),
        ordinal INTEGER NOT NULL,
        step INTEGER NOT NULL,
        origin TEXT NOT NULL,
        tool TEXT NOT NULL,
        status TEXT NOT NULL,
        PRIMARY KEY (run_id, ordinal)
    )""",
    """CREATE TABLE handoff_queue (
        sequence INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL UNIQUE REFERENCES agent_runs(id),
        ticket_id TEXT NOT NULL REFERENCES tickets(id),
        reason TEXT NOT NULL
    )""",
)


class RequestConflict(Exception):
    pass


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute("PRAGMA user_version = 1")
            elif version != 1:
                raise RuntimeError(f"Unsupported schema version: {version}")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def put_ticket(self, request_id: str, ticket: Ticket) -> str:
        payload = clean_ticket(ticket).model_dump_json()
        with self._transaction() as db:
            row = db.execute(
                "SELECT id, payload FROM tickets WHERE request_id = ?", (request_id,),
            ).fetchone()
            if row is not None:
                if row["payload"] != payload:
                    raise RequestConflict
                return row["id"]
            ticket_id = str(uuid4())
            db.execute("INSERT INTO tickets VALUES (?, ?, ?)", (ticket_id, request_id, payload))
            return ticket_id

    def ticket(self, ticket_id: str) -> Ticket | None:
        with self._connect() as db:
            row = db.execute("SELECT payload FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return Ticket.model_validate_json(row["payload"]) if row is not None else None

    @staticmethod
    def _existing_run(db: sqlite3.Connection, request_id: str, ticket_id: str) -> str | None:
        row = db.execute(
            "SELECT id, ticket_id FROM agent_runs WHERE request_id = ?", (request_id,),
        ).fetchone()
        if row is None:
            return None
        if row["ticket_id"] != ticket_id:
            raise RequestConflict
        return row["id"]

    def existing_run(self, request_id: str, ticket_id: str) -> str | None:
        with self._connect() as db:
            return self._existing_run(db, request_id, ticket_id)

    def save_run(self, request_id: str, ticket_id: str, outcome: Outcome) -> str:
        with self._transaction() as db:
            existing = self._existing_run(db, request_id, ticket_id)
            if existing is not None:
                return existing
            run_id = str(uuid4())
            db.execute(
                "INSERT INTO agent_runs VALUES (?, ?, ?, ?, ?)",
                (run_id, request_id, ticket_id, outcome.route, outcome.reason),
            )
            db.executemany(
                "INSERT INTO tool_calls VALUES (?, ?, ?, ?, ?, ?)",
                (
                    (run_id, i, event.step, event.origin, event.tool, event.status)
                    for i, event in enumerate(outcome.tools, start=1)
                ),
            )
            if outcome.route == "human":
                db.execute(
                    "INSERT INTO handoff_queue (run_id, ticket_id, reason) VALUES (?, ?, ?)",
                    (run_id, ticket_id, outcome.reason),
                )
            return run_id

    def trace(self, run_id: str) -> tuple[str, Outcome] | None:
        with self._connect() as db:
            run = db.execute(
                "SELECT ticket_id, route, reason FROM agent_runs WHERE id = ?", (run_id,),
            ).fetchone()
            if run is None:
                return None
            tools = db.execute(
                """SELECT step, origin, tool, status FROM tool_calls
                   WHERE run_id = ? ORDER BY ordinal""",
                (run_id,),
            ).fetchall()
        return run["ticket_id"], Outcome(
            route=run["route"],
            reason=run["reason"],
            tools=tuple(ToolEvent(**dict(tool)) for tool in tools),
        )

    def handoffs(self, after: int, limit: int) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT sequence, run_id, ticket_id, reason FROM handoff_queue
                   WHERE sequence > ? ORDER BY sequence LIMIT ?""",
                (after, limit),
            ).fetchall()
        return [dict(row) for row in rows]
