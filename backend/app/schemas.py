"""Response shapes. Field names are camelCase on the wire to match the frontend types in src/data.ts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class Out(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class SourceOut(Out):
    id: str
    name: str
    system: str
    owner: str
    columns: list[str]
    last_updated_days_ago: int
    migrating_to: str | None = None


class UseOut(Out):
    source: str
    columns: list[str]


class TicketOut(Out):
    id: str
    project: str
    area: str
    short: str
    title: str
    priority: str
    status: str
    uses: list[UseOut]
    after: list[str] | None = None
    acceptance: str
    suggestion: str


class PastProjectOut(Out):
    id: str
    name: str
    tags: list[str]
    annual_revenue: int
    weeks: int
    outcome: str


class RadarOut(Out):
    sources: list[SourceOut]
    tickets: list[TicketOut]
    history: list[PastProjectOut]


class HealthOut(Out):
    status: Literal["ok", "degraded"]
    version: str
    commit: str
    database: Literal["ok", "unreachable"]
