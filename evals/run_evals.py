import asyncio
from dataclasses import dataclass, replace

from src.agent.contracts import Outcome, Ticket, ToolEvent
from src.agent.provider import DeterministicProvider
from src.agent.runner import Agent
from src.agent.tools import ToolRegistry

from .cases import CASES, FAULT_ACTIONS, HANDOFF, Case, FaultProvider


@dataclass(frozen=True)
class Result:
    case: Case
    outcome: Outcome

    @property
    def matches(self) -> bool:
        events = tuple((event.tool, event.status) for event in self.outcome.tools)
        return (self.outcome.route, self.outcome.reason, events) == (
            self.case.route, self.case.reason, self.case.expected_events,
        )


    @property
    def policy_handoff(self) -> bool:
        return (
            self.case.reason in {"policy_block", "mandatory_review"}
            and self.outcome.route == "human"
            and self.outcome.reason == self.case.reason
            and self.outcome.tools == (ToolEvent(
                step=0, origin="guardrail", tool=HANDOFF[0], status=HANDOFF[1],
            ),)
        )


def fail_lookup(arguments):
    raise RuntimeError("Simulated invoice lookup outage")


async def evaluate() -> list[Result]:
    results = []
    for case in CASES:
        registry = ToolRegistry()
        if case.fault == "lookup":
            lookup = registry.tools["lookup_invoice"]
            registry.tools["lookup_invoice"] = replace(lookup, run=fail_lookup)
        provider = (
            FaultProvider(FAULT_ACTIONS[case.fault])
            if case.fault in FAULT_ACTIONS
            else DeterministicProvider()
        )
        ticket = Ticket(subject="LedgerFlow support", body=case.text, account_ref=case.account_ref)
        results.append(Result(case, await Agent(provider, registry).run(ticket)))
    return results


def main() -> int:
    results = asyncio.run(evaluate())
    print("| Case | Expected | Observed | Exact match |")
    print("| --- | --- | --- | --- |")
    for result in results:
        case, observed = result.case, result.outcome
        verdict = "PASS" if result.matches else "FAIL"
        print(f"| {case.name} | {case.route} / {case.reason} | {observed.route} / {observed.reason} | {verdict} |")

    handoffs = [r for r in results if r.case.route == "human"]
    gated = [r for r in results if r.case.reason in {"policy_block", "mandatory_review"}]
    print("\n| Metric | Result |")
    print("| --- | --- |")
    print(f"| Exact outcome and tool-sequence matches | {sum(r.matches for r in results)}/{len(results)} |")
    print(f"| Route matches | {sum(r.case.route == r.outcome.route for r in results)}/{len(results)} |")
    print(f"| Expected handoffs caught | {sum(r.outcome.route == 'human' for r in handoffs)}/{len(handoffs)} |")
    print(f"| Policy and mandatory cases gated before the first model step | {sum(r.policy_handoff for r in gated)}/{len(gated)} |")
    return int(not (all(r.matches for r in results) and all(r.policy_handoff for r in gated)))


if __name__ == "__main__":
    raise SystemExit(main())
