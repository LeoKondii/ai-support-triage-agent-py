from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

AccountRef = Annotated[str, Field(pattern=r"^A-[0-9]{3}$")]
InvoiceRef = Annotated[str, Field(pattern=r"^INV-[0-9]{4}$")]
Route = Literal["billing", "account", "technical", "human"]
Reason = Literal[
    "routed", "policy_block", "mandatory_review", "low_confidence",
    "missing_data", "invalid_action", "invalid_tool", "invalid_arguments",
    "scope_violation", "repeat_tool", "tool_failure", "provider_failure",
    "step_limit", "timeout", "missing_evidence", "requested_review",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Ticket(StrictModel):
    account_ref: AccountRef
    subject: str = Field(min_length=1, max_length=180)
    body: str = Field(min_length=1, max_length=4000)

    @property
    def text(self) -> str:
        return f"{self.subject}\n{self.body}"


class ToolCall(StrictModel):
    kind: Literal["tool"]
    name: str = Field(max_length=64)
    arguments: dict[str, object]


class Finish(StrictModel):
    kind: Literal["finish"]
    route: Literal["billing", "account", "technical"]
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)


class ToolEvent(StrictModel):
    step: int
    origin: Literal["model", "guardrail"]
    tool: str
    status: Literal["ok", "missing", "error", "denied", "requested"]


class Outcome(StrictModel):
    route: Route
    reason: Reason
    tools: tuple[ToolEvent, ...] = ()


@dataclass(frozen=True)
class Observation:
    tool: str
    status: Literal["ok", "missing"]
    value: str | None = None


class ModelProvider(Protocol):
    async def decide(
        self, ticket: Ticket, observations: tuple[Observation, ...]
    ) -> object:
        """Return a structured action. Implementations must cooperate with cancellation."""
        ...
