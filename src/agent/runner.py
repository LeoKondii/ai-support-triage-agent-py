import asyncio
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from .contracts import Finish, ModelProvider, Observation, Outcome, Reason, Ticket, ToolCall, ToolEvent
from .policy import clean_ticket, required_review
from .tools import ScopeViolation, ToolRegistry

_ACTION = TypeAdapter(Annotated[Finish | ToolCall, Field(discriminator="kind")])
_EVIDENCE = {
    "account": {"check_account_status"},
    "billing": {"check_account_status", "lookup_invoice"},
    "technical": set(),
}


class Agent:
    def __init__(
        self,
        provider: ModelProvider,
        registry: ToolRegistry | None = None,
        *,
        max_steps: int = 4,
        timeout_seconds: float = 1.0,
    ) -> None:
        if max_steps < 1 or timeout_seconds <= 0:
            raise ValueError("Agent limits must be positive")
        self.provider = provider
        self.registry = ToolRegistry() if registry is None else registry
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds

    async def run(self, ticket: Ticket) -> Outcome:
        ticket = clean_ticket(ticket)
        events: list[ToolEvent] = []
        observations: list[Observation] = []
        seen = set()
        step = 0

        def handoff(reason: Reason) -> Outcome:
            events.append(ToolEvent(
                step=step, origin="guardrail", tool="create_escalation_ticket", status="requested",
            ))
            return Outcome(route="human", reason=reason, tools=tuple(events))

        policy_reason = required_review(ticket)
        if policy_reason:
            return handoff(policy_reason)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout_seconds
        try:
            async with asyncio.timeout_at(deadline):
                for step in range(1, self.max_steps + 1):
                    try:
                        raw = await self.provider.decide(ticket.model_copy(), tuple(observations))
                    except TimeoutError:
                        raise
                    except Exception:
                        return handoff("provider_failure")
                    if loop.time() >= deadline:
                        return handoff("timeout")
                    try:
                        action = _ACTION.validate_python(raw, strict=True)
                    except ValidationError:
                        return handoff("invalid_action")
                    if isinstance(action, Finish):
                        if action.confidence < 0.8:
                            return handoff("low_confidence")
                        if not _EVIDENCE[action.route].issubset({obs.tool for obs in observations}):
                            return handoff("missing_evidence")
                        return Outcome(route=action.route, reason="routed", tools=tuple(events))

                    tool = self.registry.tools.get(action.name)
                    if tool is None:
                        events.append(ToolEvent(step=step, origin="model", tool="[unregistered]", status="denied"))
                        return handoff("invalid_tool")

                    event = {"step": step, "origin": "model", "tool": action.name}
                    try:
                        arguments = tool.schema.model_validate(action.arguments)
                        self.registry.authorize(ticket, arguments)
                    except ValidationError:
                        events.append(ToolEvent(**event, status="denied"))
                        return handoff("invalid_arguments")
                    except ScopeViolation:
                        events.append(ToolEvent(**event, status="denied"))
                        return handoff("scope_violation")

                    call_key = (action.name, arguments.model_dump_json())
                    if call_key in seen:
                        events.append(ToolEvent(**event, status="denied"))
                        return handoff("repeat_tool")
                    seen.add(call_key)
                    try:
                        observation = tool.run(arguments)
                    except Exception:
                        events.append(ToolEvent(**event, status="error"))
                        return handoff("tool_failure")
                    events.append(ToolEvent(**event, status=observation.status))
                    if loop.time() >= deadline:
                        return handoff("timeout")
                    if action.name == "create_escalation_ticket":
                        return handoff("requested_review")
                    if observation.status == "missing":
                        return handoff("missing_data")
                    observations.append(observation)
        except TimeoutError:
            return handoff("timeout")
        return handoff("step_limit")
