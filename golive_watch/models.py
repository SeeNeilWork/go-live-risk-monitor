"""One point-in-time picture of a go-live, plus the findings a check produces."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum


class WorkstreamStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETE = "complete"


class InterfaceStatus(StrEnum):
    UNTESTED = "untested"
    IN_PROGRESS = "in_progress"
    FAILED = "failed"
    PASSED = "passed"


class EnrollmentStatus(StrEnum):
    NOT_STARTED = "not_started"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    DENIED = "denied"


class DefectSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class DefectStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class Severity(StrEnum):
    WATCH = "watch"
    HIGH = "high"
    BLOCKING = "blocking"


class Recommendation(StrEnum):
    GO = "go"
    CONDITIONAL = "conditional"
    HOLD = "hold"


SEVERITY_RANK = {
    Severity.WATCH: 1,
    Severity.HIGH: 2,
    Severity.BLOCKING: 3,
}

# Alerts start at high. A watch is on the dashboard and in the ledger, and
# it stays out of the channel until it rises.
ALERT_MIN_RANK = SEVERITY_RANK[Severity.HIGH]


@dataclass(frozen=True)
class Interface:
    id: str
    name: str
    kind: str
    critical: bool
    status: InterfaceStatus
    last_tested: date | None = None
    notes: str = ""


@dataclass(frozen=True)
class Enrollment:
    id: str
    payer: str
    top_payer: bool
    volume_pct: float
    status: EnrollmentStatus


@dataclass(frozen=True)
class Defect:
    id: str
    title: str
    severity: DefectSeverity
    status: DefectStatus
    workstream_id: str
    opened: date
    owner: str


@dataclass(frozen=True)
class Workstream:
    id: str
    name: str
    owner: str
    status: WorkstreamStatus
    due: date
    critical_path: bool
    completion_pct: float
    dependencies: tuple[str, ...] = ()
    interfaces: tuple[Interface, ...] = ()
    enrollments: tuple[Enrollment, ...] = ()
    staff_required: int | None = None
    staff_complete: int | None = None
    note: str = ""


@dataclass(frozen=True)
class Policy:
    """Thresholds for one program. The scenario files carry these explicitly."""

    training_completion_pct: float = 90
    training_window_days: int = 14
    interface_blocking_within_days: int = 14
    enrollment_lead_days: int = 21
    enrollment_blocking_within_days: int = 14
    defect_age_days: int = 7
    escalation_after_days: int = 14
    noncritical_watch_within_days: int = 7
    score_penalty_blocking: int = 6
    score_penalty_high: int = 3
    score_penalty_watch: int = 1
    score_penalty_cap: int = 25
    # Optional in snapshot files. A snapshot dated more than this many days
    # before today is reported as stale.
    snapshot_max_age_days: int = 3
    weights: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Program:
    name: str
    product: str
    go_live: date
    as_of: date
    sites: tuple[str, ...]
    summary: str = ""


@dataclass(frozen=True)
class Snapshot:
    program: Program
    policy: Policy
    workstreams: tuple[Workstream, ...]
    defects: tuple[Defect, ...]
    source: str = ""

    @property
    def days_to_go_live(self) -> int:
        return (self.program.go_live - self.program.as_of).days

    def workstream(self, workstream_id: str) -> Workstream:
        for item in self.workstreams:
            if item.id == workstream_id:
                return item
        raise KeyError(workstream_id)

    def interfaces(self) -> tuple[tuple[Workstream, Interface], ...]:
        return tuple(
            (workstream, interface)
            for workstream in self.workstreams
            for interface in workstream.interfaces
        )

    def enrollments(self) -> tuple[tuple[Workstream, Enrollment], ...]:
        return tuple(
            (workstream, enrollment)
            for workstream in self.workstreams
            for enrollment in workstream.enrollments
        )


@dataclass(frozen=True)
class Finding:
    rule_id: str
    severity: Severity
    workstream_id: str
    entity_id: str
    title: str
    explanation: str
    next_step: str

    @property
    def fingerprint(self) -> str:
        return f"{self.rule_id}:{self.entity_id}"


@dataclass(frozen=True)
class GateDecision:
    progress_score: int
    readiness_score: int
    penalty: int
    raw_penalty: int
    recommendation: Recommendation
    summary: str
    reasons: tuple[str, ...]
