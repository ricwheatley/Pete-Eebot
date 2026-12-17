"""Provider-independent contracts. Costs use integer billionths of a US dollar."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,80}$")]
Tokens = Annotated[int, Field(ge=0, le=100_000_000)]
Rate = Annotated[int, Field(ge=0, le=1_000_000_000)]
Budget = Annotated[int, Field(gt=0, le=10**16)]


class UseCase(StrEnum):
    PROBE = "probe"
    NUTRITION = "nutrition"
    CONVERSATION = "conversation"
    COACH = "coach"


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class Usage(Contract):
    input_tokens: Tokens
    cached_tokens: Tokens
    output_tokens: Tokens
    reasoning_tokens: Tokens = 0
    cache_write_tokens: Tokens = 0

    @model_validator(mode="after")
    def consistent(self):
        if (
            max(self.cached_tokens, self.cache_write_tokens) > self.input_tokens
            or self.reasoning_tokens > self.output_tokens
        ):
            raise ValueError("Invalid usage breakdown")
        return self


class Route(Contract):
    model: Identifier
    pricing_version: Identifier
    # Upper bound must cover the selected model's full context, including images.
    max_input_tokens: int = Field(gt=0, le=100_000_000)
    max_output_tokens: int = Field(ge=16, le=16384)
    input_nusd: Rate = Field(gt=0)
    cached_nusd: Rate
    cache_write_extra_nusd: Rate
    output_nusd: Rate = Field(gt=0)

    def estimate(self, usage: Usage) -> int:
        return (
            (usage.input_tokens - usage.cached_tokens) * self.input_nusd
            + usage.cached_tokens * self.cached_nusd
            + usage.cache_write_tokens * self.cache_write_extra_nusd
            + usage.output_tokens * self.output_nusd
        )

    @property
    def reservation(self) -> int:
        return (
            self.max_input_tokens
            * (max(self.input_nusd, self.cached_nusd) + self.cache_write_extra_nusd)
            + self.max_output_tokens * self.output_nusd
        )


class Policy(Contract):
    enabled: bool = False
    native_food: bool = False
    native_talk: bool = False
    profiles: tuple[Annotated[int, Field(gt=0, le=2**63 - 1)], ...] = Field(
        min_length=1
    )
    daily_nusd: Budget
    monthly_nusd: Budget
    timeout_seconds: int = Field(default=20, ge=2, le=60)
    routes: dict[UseCase, Route] = Field(min_length=1)


class TalkIntent(Contract):
    """The model can select a presentation of a read, never an action or prose."""

    topic: Literal[
        "recovery",
        "morning",
        "weekly",
        "training",
        "why",
        "workouts",
        "compare",
        "goals",
        "nutrition",
        "entries",
        "saved",
        "follow_up",
        "safety",
        "greeting",
        "thanks",
        "help",
        "clarify",
    ]
    focus: Literal[
        "overall", "sleep", "heart", "protein", "calories", "running", "strength"
    ]
    period: Literal[
        "today", "yesterday", "tomorrow", "week", "last_week", "previous_week"
    ]
    explain: bool


class DailyTotals(Contract):
    """Read today's totals. The server owns both date and profile."""


@dataclass(frozen=True)
class Request:
    id: UUID
    route: Route
    timeout_seconds: int
    instructions: str = field(repr=False)
    text: str = field(repr=False)
    jpeg: bytes | None = field(default=None, repr=False)
    schema: type[Contract] | None = None
    allow_daily_totals: bool = False


Outcome = Literal[
    "success",
    "invalid_response",
    "refused",
    "timeout",
    "rate_limited",
    "rejected",
    "unavailable",
    "transport_error",
]


@dataclass(frozen=True)
class Reply:
    outcome: Outcome
    attempts: int = 1
    usage: Usage | None = None
    value: str | Contract | None = field(default=None, repr=False)


class Provider(Protocol):
    def respond(self, request: Request) -> Reply: ...


class Ledger(Protocol):
    def reserve(
        self, request_id: UUID, profile_id: int, use_case: UseCase, policy: Policy
    ) -> bool: ...
    def finish(
        self, request_id: UUID, reply: Reply, latency_ms: int, route: Route
    ) -> None: ...
