from typing import Literal

from pydantic import BaseModel, Field


class Table(BaseModel):
    id: str = Field(..., description="Unique table identifier, e.g. T01")
    name: str
    capacity: int = 8
    zone: Literal["warm_indoor", "moderate", "chilly_door"]
    wheelchair_accessible: bool = False


class Guest(BaseModel):
    id: str = Field(..., description="Unique guest identifier, e.g. G001")
    name: str
    family_id: str
    age_group: Literal["senior", "adult", "child"]
    needs_wheelchair: bool = False
    needs_warmth: bool = False
    vip: bool = False


class Conflict(BaseModel):
    guest_a_id: str
    guest_b_id: str
    reason: str


class MoveRecord(BaseModel):
    guest_id: str
    guest_name: str
    from_table: str
    to_table: str


class SeatingResult(BaseModel):
    assignments: dict[str, str]
    solve_time_ms: float
    status: str
    hard_violations: int
    warmth_score: int
    moves: list[MoveRecord]
    summary: str
