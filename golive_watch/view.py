"""View model for the dashboard. The Streamlit file only draws this."""

from __future__ import annotations

from dataclasses import dataclass

from golive_watch.models import Finding, GateDecision, Severity, Snapshot
from golive_watch.text import checkpoint_label, format_date, format_pct, human_status


@dataclass(frozen=True)
class RiskCount:
    workstream: str
    severity: str
    count: int


@dataclass(frozen=True)
class WorkstreamRow:
    id: str
    name: str
    owner: str
    status: str
    due: str
    completion_pct: float
    overdue: bool
    note: str


@dataclass(frozen=True)
class BoardRow:
    name: str
    detail: str
    status: str
    owner: str
    extra: str


@dataclass(frozen=True)
class Milestone:
    when: str
    label: str
    state: str


@dataclass(frozen=True)
class ViewModel:
    program_name: str
    product: str
    summary: str
    checkpoint: str
    as_of: str
    go_live: str
    days_to_go_live: int
    elapsed_pct: int
    readiness_score: int
    progress_score: int
    penalty: int
    raw_penalty: int
    recommendation: str
    summary_line: str
    reasons: tuple[str, ...]
    blocking_count: int
    high_count: int
    watch_count: int
    findings: tuple[Finding, ...]
    risk_counts: tuple[RiskCount, ...]
    workstreams: tuple[WorkstreamRow, ...]
    interfaces: tuple[BoardRow, ...]
    enrollments: tuple[BoardRow, ...]
    defects: tuple[BoardRow, ...]
    milestones: tuple[Milestone, ...]


def build_view(snapshot: Snapshot, findings: list[Finding], decision: GateDecision) -> ViewModel:
    names = {item.id: item.name for item in snapshot.workstreams}
    counts: dict[tuple[str, str], int] = {}
    for finding in findings:
        key = (names.get(finding.workstream_id, finding.workstream_id), finding.severity.value)
        counts[key] = counts.get(key, 0) + 1
    risk_counts = tuple(
        RiskCount(workstream=workstream, severity=severity, count=count)
        for (workstream, severity), count in sorted(counts.items())
    )
    as_of = snapshot.program.as_of
    return ViewModel(
        program_name=snapshot.program.name,
        product=snapshot.program.product,
        summary=snapshot.program.summary,
        checkpoint=checkpoint_label(snapshot.days_to_go_live),
        as_of=format_date(as_of),
        go_live=format_date(snapshot.program.go_live),
        days_to_go_live=snapshot.days_to_go_live,
        elapsed_pct=_elapsed(snapshot.days_to_go_live),
        readiness_score=decision.readiness_score,
        progress_score=decision.progress_score,
        penalty=decision.penalty,
        raw_penalty=decision.raw_penalty,
        recommendation=decision.recommendation.value,
        summary_line=decision.summary,
        reasons=decision.reasons,
        blocking_count=sum(1 for item in findings if item.severity == Severity.BLOCKING),
        high_count=sum(1 for item in findings if item.severity == Severity.HIGH),
        watch_count=sum(1 for item in findings if item.severity == Severity.WATCH),
        findings=tuple(findings),
        risk_counts=risk_counts,
        workstreams=tuple(_workstream_row(snapshot, item) for item in snapshot.workstreams),
        interfaces=tuple(
            BoardRow(
                name=interface.name,
                detail=interface.kind + (" · critical" if interface.critical else " · not critical"),
                status=interface.status.value,
                owner=workstream.owner,
                extra=interface.notes,
            )
            for workstream, interface in snapshot.interfaces()
        ),
        enrollments=tuple(
            BoardRow(
                name=enrollment.payer,
                detail=(
                    f"{format_pct(enrollment.volume_pct)}% of volume"
                    + (" · top payer" if enrollment.top_payer else "")
                ),
                status=enrollment.status.value,
                owner=workstream.owner,
                extra="",
            )
            for workstream, enrollment in snapshot.enrollments()
        ),
        defects=tuple(
            BoardRow(
                name=defect.id,
                detail=defect.title,
                status=defect.status.value,
                owner=defect.owner,
                extra=f"{defect.severity.value} · opened {format_date(defect.opened)}",
            )
            for defect in snapshot.defects
        ),
        milestones=_milestones(snapshot),
    )


def _workstream_row(snapshot: Snapshot, workstream) -> WorkstreamRow:
    overdue = (
        workstream.due < snapshot.program.as_of and workstream.status.value != "complete"
    )
    return WorkstreamRow(
        id=workstream.id,
        name=workstream.name,
        owner=workstream.owner,
        status=human_status(workstream.status.value),
        due=format_date(workstream.due),
        completion_pct=workstream.completion_pct,
        overdue=overdue,
        note=workstream.note,
    )


def _elapsed(days_to_go_live: int, window: int = 30) -> int:
    done = window - days_to_go_live
    return max(0, min(100, round(done / window * 100)))


def _milestones(snapshot: Snapshot) -> tuple[Milestone, ...]:
    as_of = snapshot.program.as_of
    rows = [
        Milestone(format_date(as_of), "This check", "today"),
    ]
    for workstream in snapshot.workstreams:
        if workstream.status.value == "complete":
            state = "done"
        elif workstream.due < as_of:
            state = "overdue"
        else:
            state = "due"
        rows.append(Milestone(format_date(workstream.due), f"{workstream.name} due", state))
    rows.append(Milestone(format_date(snapshot.program.go_live), "Go-live", "golive"))
    return tuple(rows)
