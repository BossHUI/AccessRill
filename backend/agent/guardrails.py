"""Task scope and per-attempt accounting, independent of model instructions."""

from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from ..models import Window


class Scope(Window):
    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def iso_time(cls, value):
        if (
            isinstance(value, (int, float))
            or isinstance(value, str)
            and "T" not in value.upper()
        ):
            raise ValueError("请使用带时区的 ISO 8601 时间")
        return datetime.fromisoformat(value) if isinstance(value, str) else value

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    source_id: int = Field(gt=0, le=2**63 - 1)
    start_time: AwareDatetime
    end_time: AwareDatetime
    actor: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    skill_version: str = Field(default="general-v1", pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    focus: Literal["overview", "errors", "latency", "traffic"] = "overview"
    strategy: Literal["full", "sliding", "mask", "summary"] = "full"

    @model_validator(mode="after")
    def precision(self):
        if self.start_time.microsecond % 1000 or self.end_time.microsecond % 1000:
            raise ValueError("窗口精度最多为毫秒")
        return self

    def window(self):
        return dict(
            source_id=self.source_id,
            granularity=self.granularity,
            start_time=self.start_time.astimezone(UTC)
            .isoformat()
            .replace("+00:00", "Z"),
            end_time=self.end_time.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        )


class Budget(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False
    )
    rounds: int = Field(8, ge=0, le=100)
    tools: int = Field(10, ge=0, le=100)
    tokens: int = Field(64000, ge=0)
    output_tokens: int = Field(512, ge=1, le=8192)
    seconds: float = Field(60, gt=0)
    timeout: float = Field(10, gt=0)
    retries: int = Field(1, ge=0, le=3)
    cost_microusd: int = Field(0, ge=0)


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    input_tokens: int = Field(ge=0, le=10**9)
    output_tokens: int = Field(ge=0, le=10**9)
    estimated: bool = False


class Pricing(BaseModel):
    """USD per million tokens. One token costs the same number of micro-USD."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    input_rate: Decimal = Field(gt=0)
    output_rate: Decimal = Field(gt=0)

    def charge(self, usage):
        amount = (
            self.input_rate * usage.input_tokens
            + self.output_rate * usage.output_tokens
        )
        return int(amount.to_integral_value(rounding=ROUND_CEILING))


class Stop(Exception):
    """Only fixed reason codes may be shown in the task trace."""


class Meter:
    def __init__(self, budget, pricing):
        self.budget, self.pricing = budget, pricing
        self.rounds = self.tools = self.tokens = self.cost_microusd = 0
        self.estimated = False

    def cost(self, usage):
        return self.pricing.charge(usage) if self.pricing else 0

    def check(self, reserve=None):
        b = self.budget
        if (
            self.tokens
            + (reserve.input_tokens + reserve.output_tokens if reserve else 0)
            > b.tokens
        ):
            raise Stop("token_budget")
        if (
            self.cost_microusd + (self.cost(reserve) if reserve else 0)
            > b.cost_microusd
        ):
            raise Stop("cost_budget")
        if reserve and self.rounds >= b.rounds:
            raise Stop("round_budget")
        if not reserve and self.tools >= b.tools:
            raise Stop("tool_budget")

    def charge(self, usage):
        self.tokens += usage.input_tokens + usage.output_tokens
        self.cost_microusd += self.cost(usage)
        self.estimated |= usage.estimated
        if self.tokens > self.budget.tokens:
            raise Stop("token_budget")
        if self.cost_microusd > self.budget.cost_microusd:
            raise Stop("cost_budget")
