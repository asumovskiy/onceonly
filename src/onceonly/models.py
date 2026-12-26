from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RunSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scenario: Literal["parallel", "timeout", "conflict", "unique"] = "parallel"
    planned: int = Field(default=20, ge=1, le=50)
    quantity: int = Field(default=1, ge=1, le=100)
    stock: int = Field(default=100, ge=1, le=1000)


class Reservation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    quantity: int = Field(ge=1, le=100)


class Receipt(BaseModel):
    reservation_id: str
    quantity: int
    remaining: int


class InsufficientStock(BaseModel):
    error: Literal["insufficient_stock"] = "insufficient_stock"
    remaining: int


class KeyMismatch(BaseModel):
    error: Literal["key_mismatch"] = "key_mismatch"


class RunSummary(RunSpec):
    id: str
    started_at: str
    remaining: int
    total: int
    keys: int
    created: int
    replayed: int
    conflicts: int
    unavailable: int


class Attempt(BaseModel):
    number: int
    key: str
    quantity: int
    outcome: Literal["created", "replayed", "conflict", "unavailable"]
    arrived_at: str
    elapsed_us: int
    remaining: int
    delay_ms: int
    status: Literal[201, 409]
    response: Receipt | InsufficientStock | KeyMismatch


class RunDetail(RunSummary):
    attempts: list[Attempt]
