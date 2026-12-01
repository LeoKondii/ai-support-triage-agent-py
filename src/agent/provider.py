import re

from .contracts import Observation, Ticket


def tool(name: str, **arguments: str) -> dict:
    return {"kind": "tool", "name": name, "arguments": arguments}


def finish(route: str, confidence: float) -> dict:
    return {"kind": "finish", "route": route, "confidence": confidence}


class DeterministicProvider:
    async def decide(self, ticket: Ticket, observations: tuple[Observation, ...]) -> object:
        text = ticket.text.upper()
        billing = bool(re.search(r"\b(?:INVOICE|BILLING|INV-[0-9]{4})\b", text))
        account = bool(re.search(r"\b(?:ACCOUNT STATUS|SUSPENSION|SUSPENDED)\b", text))
        technical = bool(re.search(r"\b(?:ERROR|TIMEOUT|WEBHOOK|API|EXPORT FAILED)\b", text))
        if sum((billing, account, technical)) != 1:
            return finish("technical", 0.25)
        if technical:
            return finish("technical", 0.94)
        if not observations:
            return tool("check_account_status", account_ref=ticket.account_ref)
        if account:
            return finish("account", 0.96)
        if len(observations) == 1:
            identifiers = set(re.findall(r"\bINV-[0-9]{4}\b", text))
            if len(identifiers) != 1:
                return finish("billing", 0.45)
            return tool("lookup_invoice", account_ref=ticket.account_ref, invoice_ref=identifiers.pop())
        return finish("billing", 0.98)
