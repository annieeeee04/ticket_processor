"""Response shapes. Field names are camelCase on the wire to match the frontend types in src/data.ts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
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


class AlertOut(Out):
    id: int
    change: dict  # same shape as the frontend's Change type
    level: int
    direct: list[str]
    downstream: list[str]
    fix: str
    status: Literal["open", "held", "approved", "logged"]
    detected_at: datetime
    latency_sec: int | None = None
    resolved_by: str | None = None
    resolved_via: Literal["radar", "slack"] | None = None
    requests: list[dict] = []  # see app/alerting.py: ask / propose / reply
    runs: list[dict] = []  # the agent's change runs for this alert (app/runs.py)


class ScanOut(Out):
    scanned_at: datetime
    alerts: list[AlertOut]  # only the ones this scan created
    sources: list[SourceOut]  # the catalog as the watcher sees it now


class UpstreamActionOut(Out):
    id: str
    team: str
    label: str
    description: str
    applied_at: datetime | None = None
    alert_id: int | None = None  # the first alert the watcher raised for it, once found


class ResolveIn(Out):
    action: Literal["approve", "hold"]


class RequestIn(Out):
    kind: Literal["question", "proposal"]
    text: str = Field(min_length=1, max_length=1000)


class RunStepIn(Out):
    action: Literal["run", "skip", "all"]
    step: int | None = None  # for run / skip: the step number, which must be the next one


class ReplyIn(Out):
    decision: Literal["answer", "approve", "reject"]
    text: str = Field(default="", max_length=1000)


class PersonOut(Out):
    id: str
    name: str
    team: str
    team_name: str
    role: str


class SessionOut(Out):
    account: str | None = None  # the username signed in
    is_admin: bool = False
    me: PersonOut | None = None  # who actions are done as (the admin: whoever they act as)


class PeopleOut(Out):
    teams: list[dict]
    people: list[PersonOut]
    me: PersonOut | None = None
    session: SessionOut | None = None
    idle_minutes: int = 30  # the page signs you out after this long without activity


class AdminPeopleOut(Out):
    total: int
    people: list[PersonOut]


class SignInIn(Out):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class ActAsIn(Out):
    person_id: str | None = None  # None: stop acting as anyone


class AccountRequestIn(Out):
    """Ask to change your username or password; your current password confirms it's you."""

    kind: Literal["username", "password"]
    current: str = Field(min_length=1, max_length=200)
    username: str | None = Field(default=None, max_length=100)
    password: str | None = Field(default=None, max_length=200)


class AccountRequestOut(Out):
    id: int
    account: str  # the username when it was asked
    kind: Literal["username", "password"]
    new_username: str | None = None
    status: Literal["pending", "approved", "rejected", "cancelled"]
    created_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None
    note: str | None = None


class ChangeLimitOut(Out):
    kind: Literal["username", "password"]
    max: int
    window: str  # "30 minutes"
    used: int
    next_at: datetime | None = None  # when one more is allowed, if none are left


class AccountSettingsOut(Out):
    username: str
    limits: list[ChangeLimitOut]
    requests: list[AccountRequestOut]
    needs_approval: bool
    pending_for_admin: int | None = None


class AccountDecisionIn(Out):
    approve: bool
    note: str | None = Field(default=None, max_length=300)


# ── Milestone 3: ideas, decisions and the activity log ──────────────────────────


class AssumptionOut(Out):
    text: str
    owner: Literal["PM", "TPM", "Dev"]
    confirmed: bool
    confirmed_by: str | None = None


class Revenue(Out):
    low: int
    high: int


class SimilarOut(Out):
    project: str  # past project id
    score: float


class TicketEffortOut(Out):
    id: str
    p50_days: float
    p90_days: float


class EffortOut(Out):
    """The effort model's estimate: the critical path through the idea's tickets."""

    model: str  # model_versions.version
    p50_weeks: float
    p90_weeks: float
    tickets: list[TicketEffortOut]


class EvaluationOut(Out):
    id: int
    model_version: str
    revenue: Revenue | None = None
    weeks: float | None = None  # P50 when the effort model is used
    weeks_p90: float | None = None
    effort: EffortOut | None = None
    feasibility: Literal["High", "Medium", "Low"]
    recommendation: Literal["go", "validate", "pass", "insufficient"]
    reason: str
    risks: list[str]
    similar: list[SimilarOut]
    created_at: datetime


class IdeaOut(Out):
    id: str
    title: str
    pitch: str
    tags: list[str]
    project: str
    assumptions: list[AssumptionOut]
    tickets: list[dict]  # drafted tickets, in the frontend's TicketDraft shape
    origin: Literal["seed", "radar"]
    decision: Literal["go", "validate", "pass"] | None = None  # the latest one
    evaluation: EvaluationOut | None = None  # the latest one
    drafted_model: str | None = None  # set when Claude drafted the tickets


class NewIdeaIn(Out):
    title: str = Field(min_length=3, max_length=120)
    pitch: str = Field(min_length=3, max_length=600)
    tags: list[str] = Field(min_length=1, max_length=10)


class AssumptionIn(Out):
    confirmed: bool


class DecisionIn(Out):
    decision: Literal["go", "validate", "pass"]


class DecisionOut(Out):
    idea: IdeaOut
    published: list[str]  # ticket ids created by a Go


class EventOut(Out):
    id: int
    at: datetime
    actor: Literal["system", "agent", "you", "upstream"]
    via: Literal["radar", "slack"] | None = None
    kind: str
    text: str
    subject_type: str | None = None
    subject_id: str | None = None
    person: str | None = None


# ── Milestone 4: Claude ─────────────────────────────────────────────────────────


class BudgetOut(Out):
    configured: bool  # an API key is set
    model: str
    spent_usd: float  # this calendar month (UTC)
    cap_usd: float


class ModelOut(Out):
    """A trained model in the registry (GET /api/models)."""

    version: str
    name: str
    trained_at: datetime
    rows: int
    promoted: bool
    metrics: dict
