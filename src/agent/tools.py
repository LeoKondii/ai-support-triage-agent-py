from dataclasses import dataclass
from typing import Callable

from .contracts import AccountRef, InvoiceRef, Observation, StrictModel, Ticket


class AccountArgs(StrictModel):
    account_ref: AccountRef


class InvoiceArgs(AccountArgs):
    invoice_ref: InvoiceRef


class EscalationArgs(StrictModel):
    pass


@dataclass(frozen=True)
class Tool:
    schema: type[StrictModel]
    run: Callable[[StrictModel], Observation]


class ScopeViolation(Exception):
    pass


class ToolRegistry:
    def __init__(self) -> None:
        self.tools = {
            "check_account_status": Tool(AccountArgs, self._check_account),
            "lookup_invoice": Tool(InvoiceArgs, self._lookup_invoice),
            "create_escalation_ticket": Tool(EscalationArgs, self._escalate),
        }

    @staticmethod
    def authorize(ticket: Ticket, arguments: StrictModel) -> None:
        if isinstance(arguments, AccountArgs) and arguments.account_ref != ticket.account_ref:
            raise ScopeViolation

    @staticmethod
    def _check_account(arguments: AccountArgs) -> Observation:
        status = {"A-101": "active", "A-202": "suspended"}.get(arguments.account_ref)
        return Observation("check_account_status", "ok" if status else "missing", status)

    @staticmethod
    def _lookup_invoice(arguments: InvoiceArgs) -> Observation:
        status = {
            ("A-101", "INV-1001"): "paid",
            ("A-101", "INV-1002"): "open",
            ("A-202", "INV-2001"): "overdue",
        }.get((arguments.account_ref, arguments.invoice_ref))
        return Observation("lookup_invoice", "ok" if status else "missing", status)

    @staticmethod
    def _escalate(arguments: EscalationArgs) -> Observation:
        # Persistence happens in the same transaction as the run.
        return Observation("create_escalation_ticket", "ok")
