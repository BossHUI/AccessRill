from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, model_validator


class Window(BaseModel):
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    scope: Literal["day", "all"] = "day"
    granularity: Literal["minute", "hour", "day"] = "hour"
    source_id: int | None = Field(None, gt=0, le=2**63 - 1)

    @model_validator(mode="after")
    def ordered(self):
        if self.start_time and self.end_time and self.start_time >= self.end_time:
            raise ValueError("时间范围无效")
        return self


class ImportResult(BaseModel):
    source_id: int
    imported: int
    skipped: int
    errors: int
    next_offset: int
    state: str
    duration_seconds: float


class Overview(BaseModel):
    total_requests: int
    unique_ips: int
    error_count: int
    error_rate: float | None
    avg_response_time: float | None
    model_config = {"extra": "allow"}


AlertStatus = Literal["open", "resolved"]
