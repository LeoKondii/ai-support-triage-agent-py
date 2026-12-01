from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from ..agent.contracts import Outcome, Reason, StrictModel, Ticket
from ..agent.provider import DeterministicProvider
from ..agent.runner import Agent
from ..storage.sqlite import RequestConflict, Store

RequestId = Annotated[UUID, Field(strict=False)]


class Ingest(Ticket):
    request_id: RequestId


class RunRequest(StrictModel):
    request_id: RequestId
    ticket_id: RequestId


class TicketReceipt(StrictModel):
    ticket_id: UUID


class RunTrace(StrictModel):
    run_id: UUID
    ticket_id: UUID
    outcome: Outcome


class ErrorResponse(StrictModel):
    detail: str


class Replay(StrictModel):
    matches_saved: bool
    replayed: Outcome


class Handoff(StrictModel):
    sequence: int
    run_id: RequestId
    ticket_id: RequestId
    reason: Reason


def create_app(db_path: Path | None = None, *, agent: Agent | None = None) -> FastAPI:
    store = Store(Path("data/ledgerflow.sqlite3") if db_path is None else db_path)
    agent = Agent(DeterministicProvider()) if agent is None else agent
    app = FastAPI(
        title="LedgerFlow Support Desk",
        docs_url=None,
        redoc_url=None,
        responses={422: {"model": ErrorResponse, "description": "Invalid request"}},
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": "Invalid request"})

    @app.exception_handler(RequestConflict)
    async def conflicting_request(_request: Request, _error: RequestConflict) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": "Request ID already used for different input"})

    def read_trace(run_id: UUID) -> RunTrace:
        trace = store.trace(str(run_id))
        if trace is None:
            raise HTTPException(status_code=404, detail="Run not found")
        ticket_id, outcome = trace
        return RunTrace(run_id=run_id, ticket_id=UUID(ticket_id), outcome=outcome)

    @app.post("/tickets", status_code=201)
    def ingest(payload: Ingest) -> TicketReceipt:
        ticket = Ticket(**payload.model_dump(exclude={"request_id"}))
        return TicketReceipt(ticket_id=UUID(store.put_ticket(str(payload.request_id), ticket)))

    @app.get("/tickets/{ticket_id}")
    def get_ticket(ticket_id: UUID) -> Ticket:
        ticket = store.ticket(str(ticket_id))
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return ticket

    @app.post("/triage")
    async def triage(payload: RunRequest) -> RunTrace:
        request_id, ticket_id = str(payload.request_id), str(payload.ticket_id)
        run_id = await run_in_threadpool(store.existing_run, request_id, ticket_id)
        if run_id is None:
            ticket = await run_in_threadpool(store.ticket, ticket_id)
            if ticket is None:
                raise HTTPException(status_code=404, detail="Ticket not found")
            outcome = await agent.run(ticket)
            run_id = await run_in_threadpool(store.save_run, request_id, ticket_id, outcome)
        return await run_in_threadpool(read_trace, UUID(run_id))

    @app.get("/runs/{run_id}")
    def get_trace(run_id: UUID) -> RunTrace:
        return read_trace(run_id)

    @app.post("/runs/{run_id}/replay")
    async def replay(run_id: UUID) -> Replay:
        saved = await run_in_threadpool(read_trace, run_id)
        ticket = await run_in_threadpool(store.ticket, str(saved.ticket_id))
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        replayed = await agent.run(ticket)
        return Replay(matches_saved=replayed == saved.outcome, replayed=replayed)

    @app.get("/handoffs")
    def handoffs(
        after: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> list[Handoff]:
        return [Handoff(**row) for row in store.handoffs(after, limit)]

    return app
