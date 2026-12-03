"""Rule checks. Each one returns findings or nothing. Silence is the normal case."""

from __future__ import annotations

from datetime import date

from golive_watch.models import (
    SEVERITY_RANK,
    DefectSeverity,
    DefectStatus,
    EnrollmentStatus,
    Finding,
    InterfaceStatus,
    Severity,
    Snapshot,
    WorkstreamStatus,
)
from golive_watch.text import count_phrase, days_phrase, format_date, format_pct, human_status

_CONSEQUENCE = {
    "HL7 ADT": "admissions and discharges will not cross into the new system",
    "HL7 SIU": "the schedule will not match the front desk",
    "HL7 ORM": "orders will not leave the new system",
    "HL7 DFT": "charges will not pass from clinical documentation into billing",
    "X12 837P": "professional claims will not go out",
    "X12 835": "remittances will not post, and payment posting becomes manual",
    "X12 270": "eligibility will not run inside the new system",
    "SMS": "patients will not get the automated reminder",
}


STALE_SNAPSHOT_RULE_ID = "snapshot_stale"
STALE_SNAPSHOT_ENTITY_ID = "snapshot"
STALE_SNAPSHOT_FINGERPRINT = f"{STALE_SNAPSHOT_RULE_ID}:{STALE_SNAPSHOT_ENTITY_ID}"


def run_rules(snapshot: Snapshot) -> list[Finding]:
    findings = [
        *training_completion(snapshot),
        *interface_readiness(snapshot),
        *overdue_dependencies(snapshot),
        *payer_enrollment(snapshot),
        *high_severity_defects(snapshot),
    ]
    findings.sort(key=lambda item: (-SEVERITY_RANK[item.severity], item.rule_id, item.entity_id))
    return findings


def snapshot_staleness(snapshot: Snapshot, today: date) -> list[Finding]:
    """A snapshot nobody has updated. Every other rule trusts the snapshot's own date.

    This is not part of run_rules because it compares the snapshot to the wall
    clock. The daily check calls it with today's date.
    """
    as_of = snapshot.program.as_of
    limit = snapshot.policy.snapshot_max_age_days
    age = (today - as_of).days
    if age <= limit:
        return []
    return [
        Finding(
            rule_id=STALE_SNAPSHOT_RULE_ID,
            severity=Severity.BLOCKING,
            workstream_id=STALE_SNAPSHOT_ENTITY_ID,
            entity_id=STALE_SNAPSHOT_ENTITY_ID,
            title="Snapshot is stale",
            explanation=(
                f"The snapshot is dated {format_date(as_of)}, {count_phrase(age, 'day')} before "
                f"today ({format_date(today)}). The policy allows {count_phrase(limit, 'day')}. "
                f"Every rule reads the snapshot's own date, so a file nobody updates keeps "
                f"showing the same picture, and the daily check stays quiet even if things have changed."
            ),
            next_step=(
                "Whoever keeps the snapshot should update it with current status and today's as_of date, "
                "then run the check again. Until then, treat this go/no-go call as out of date."
            ),
        )
    ]


def training_completion(snapshot: Snapshot) -> list[Finding]:
    """Training below the plan inside the final window is a hold."""
    workstream = next((item for item in snapshot.workstreams if item.id == "training"), None)
    if workstream is None or workstream.status == WorkstreamStatus.COMPLETE:
        return []
    policy = snapshot.policy
    days = snapshot.days_to_go_live
    if days > policy.training_window_days:
        return []
    if workstream.completion_pct >= policy.training_completion_pct:
        return []
    headcount = ""
    if workstream.staff_required is not None and workstream.staff_complete is not None:
        remaining = workstream.staff_required - workstream.staff_complete
        headcount = (
            f" {workstream.staff_complete} of {workstream.staff_required} staff "
            f"have a completed session, so {remaining} are still outstanding."
        )
    explanation = (
        f"Training is recorded at {format_pct(workstream.completion_pct)}%."
        f"{headcount} The plan requires {format_pct(policy.training_completion_pct)}% "
        f"by {policy.training_window_days} days before go-live, and this check is "
        f"{days_phrase(days)}. Staff who are not trained on {snapshot.program.product} "
        f"will not be able to register a patient or take a payment on day one."
    )
    next_step = (
        f"{workstream.owner} should publish the makeup schedule, name the sites it covers, "
        f"and record the new completion in the snapshot before the go/no-go meeting."
    )
    return [
        Finding(
            rule_id="training_completion",
            severity=Severity.BLOCKING,
            workstream_id=workstream.id,
            entity_id=workstream.id,
            title="Training completion",
            explanation=explanation,
            next_step=next_step,
        )
    ]


def interface_readiness(snapshot: Snapshot) -> list[Finding]:
    """A failed, untested, or still-in-testing interface. Critical ones can hold the date near go-live."""
    findings: list[Finding] = []
    days = snapshot.days_to_go_live
    policy = snapshot.policy
    for workstream, interface in snapshot.interfaces():
        if interface.status == InterfaceStatus.PASSED:
            continue
        severity = _interface_severity(interface, days, policy)
        if severity is None:
            continue
        findings.append(
            Finding(
                rule_id="interface_readiness",
                severity=severity,
                workstream_id=workstream.id,
                entity_id=interface.id,
                title=_interface_title(interface),
                explanation=_interface_explanation(interface, days, snapshot.program.product),
                next_step=_interface_next(interface, workstream.owner),
            )
        )
    return findings


def overdue_dependencies(snapshot: Snapshot) -> list[Finding]:
    """An overdue, unfinished dependency on a workstream that is not done yet."""
    findings: list[Finding] = []
    as_of = snapshot.program.as_of
    for workstream in snapshot.workstreams:
        if workstream.status == WorkstreamStatus.COMPLETE:
            continue
        for dependency_id in workstream.dependencies:
            dependency = snapshot.workstream(dependency_id)
            if dependency.status == WorkstreamStatus.COMPLETE:
                continue
            if dependency.due >= as_of:
                continue
            severity = Severity.BLOCKING if workstream.critical_path else Severity.HIGH
            path_line = (
                f"{workstream.name} is on the critical path and lists {dependency.name} as a dependency, "
                f"so it cannot finish cleanly while this is open."
                if workstream.critical_path
                else (
                    f"{workstream.name} lists {dependency.name} as a dependency. "
                    f"{workstream.name} is not on the critical path, so this does not hold the date by itself."
                )
            )
            findings.append(
                Finding(
                    rule_id="overdue_dependency",
                    severity=severity,
                    workstream_id=workstream.id,
                    entity_id=f"{workstream.id}:{dependency.id}",
                    title=f"{dependency.name} blocks {workstream.name}",
                    explanation=(
                        f"{dependency.name} was due {format_date(dependency.due)} and is still "
                        f"{human_status(dependency.status.value)}. {path_line} "
                        f"{dependency.name} is owned by {dependency.owner}."
                    ),
                    next_step=(
                        f"{dependency.owner} should give {workstream.owner} a revised finish date "
                        f"that is still before {format_date(snapshot.program.go_live)}, "
                        f"or the go-live date should move."
                    ),
                )
            )
    return findings


def payer_enrollment(snapshot: Snapshot) -> list[Finding]:
    """Top payers need an approval before the lead time runs out. A denial always counts."""
    findings: list[Finding] = []
    days = snapshot.days_to_go_live
    policy = snapshot.policy
    for workstream, enrollment in snapshot.enrollments():
        if enrollment.status == EnrollmentStatus.APPROVED:
            continue
        severity = _enrollment_severity(enrollment, days, policy)
        if severity is None:
            continue
        findings.append(
            Finding(
                rule_id="payer_enrollment",
                severity=severity,
                workstream_id=workstream.id,
                entity_id=enrollment.id,
                title=enrollment.payer,
                explanation=_enrollment_explanation(enrollment, days, policy),
                next_step=(
                    f"{workstream.owner} should escalate {enrollment.payer} with the payer's EDI desk, "
                    f"and record the approval in the snapshot. Until then, claims for this payer have nowhere to go."
                ),
            )
        )
    return findings


def high_severity_defects(snapshot: Snapshot) -> list[Finding]:
    """An open high defect. It blocks once it has been open past the age limit."""
    findings: list[Finding] = []
    policy = snapshot.policy
    as_of = snapshot.program.as_of
    for defect in snapshot.defects:
        if defect.status != DefectStatus.OPEN or defect.severity != DefectSeverity.HIGH:
            continue
        age = max(0, (as_of - defect.opened).days)
        severity = Severity.BLOCKING if age >= policy.defect_age_days else Severity.HIGH
        age_line = (
            f" The plan treats {policy.defect_age_days} days as the point where an open high defect blocks go-live."
            if severity == Severity.BLOCKING
            else (
                f" It becomes a hold if it is still open at {policy.defect_age_days} days."
            )
        )
        findings.append(
            Finding(
                rule_id="high_severity_defect",
                severity=severity,
                workstream_id=defect.workstream_id,
                entity_id=defect.id,
                title=defect.id,
                explanation=(
                    f"{defect.id} is high severity and has been open {age} days, "
                    f"since {format_date(defect.opened)}. {defect.title}. "
                    f"Owner: {defect.owner}. A high defect that is still open ships on day one "
                    f"unless there is a written workaround.{age_line}"
                ),
                next_step=(
                    f"{defect.owner} should close {defect.id} with a retest, or write a workaround "
                    f"the cutover lead has accepted, and update the snapshot."
                ),
            )
        )
    return findings


def _interface_severity(interface, days: int, policy) -> Severity | None:
    near_blocking = days <= policy.interface_blocking_within_days
    near_watch = days <= policy.noncritical_watch_within_days
    if interface.status == InterfaceStatus.FAILED:
        if interface.critical and near_blocking:
            return Severity.BLOCKING
        return Severity.HIGH
    if interface.status == InterfaceStatus.UNTESTED:
        if interface.critical and near_blocking:
            return Severity.BLOCKING
        if interface.critical:
            return Severity.WATCH
        if near_watch:
            return Severity.WATCH
        return None
    if interface.status == InterfaceStatus.IN_PROGRESS and interface.critical and near_blocking:
        # Still in testing is not a pass. Inside the blocking window it holds the
        # date the same way an untested critical interface does.
        return Severity.BLOCKING
    return None


def _interface_title(interface) -> str:
    return interface.name


def _interface_next(interface, owner: str) -> str:
    if interface.status == InterfaceStatus.UNTESTED:
        return (
            f"{owner} should run the {interface.kind} test, attach the result to the snapshot, "
            f"and set the status to passed or failed. Untested is not a pass."
        )
    if interface.status == InterfaceStatus.IN_PROGRESS:
        return (
            f"{owner} should finish the {interface.kind} test and record a pass or a fail. "
            f"In progress is not a pass."
        )
    return (
        f"{owner} should rerun the {interface.kind} test, attach the result to the snapshot, "
        f"and leave the status as failed until that result is a pass."
    )


def _interface_explanation(interface, days: int, product: str) -> str:
    if interface.last_tested:
        tested = f" The last test was {format_date(interface.last_tested)}."
    else:
        tested = " There is no test date on the snapshot."
    note = f" Note from the team: {interface.notes}" if interface.notes else ""
    effect = _CONSEQUENCE.get(interface.kind, f"the {interface.kind} workflow is not ready for cutover")
    critical = (
        " It is marked critical."
        if interface.critical
        else " The project did not mark it critical, so it does not hold the date by itself."
    )
    if interface.status == InterfaceStatus.FAILED:
        state = f"{interface.name} ({interface.kind}) failed."
    elif interface.status == InterfaceStatus.UNTESTED:
        state = f"{interface.name} ({interface.kind}) has no passing test."
    else:
        state = f"{interface.name} ({interface.kind}) is still in testing."
    return (
        f"{state}{tested}{note}{critical} "
        f"This check is {days_phrase(days)}. If it is not a pass by go-live, {effect} in {product}."
    )


def _enrollment_severity(enrollment, days: int, policy) -> Severity | None:
    if enrollment.status == EnrollmentStatus.DENIED:
        return Severity.BLOCKING if enrollment.top_payer else Severity.HIGH
    if enrollment.top_payer:
        if days > policy.enrollment_lead_days:
            return None
        if days <= policy.enrollment_blocking_within_days:
            return Severity.BLOCKING
        return Severity.HIGH
    if days <= policy.enrollment_blocking_within_days:
        return Severity.WATCH
    return None


def _enrollment_explanation(enrollment, days: int, policy) -> str:
    status = human_status(enrollment.status.value)
    share = f"{format_pct(enrollment.volume_pct)}% of billed volume"
    when = days_phrase(days)
    if enrollment.status == EnrollmentStatus.DENIED:
        hold = "This holds the date." if enrollment.top_payer else "This does not hold the date by itself."
        return (
            f"{enrollment.payer} denied the enrollment ({share}). "
            f"Claims for this payer cannot go out until the denial is resolved or the volume is routed another way. "
            f"{hold}"
        )
    if enrollment.top_payer and days <= policy.enrollment_blocking_within_days:
        return (
            f"{enrollment.payer} is a top payer ({share}) and the enrollment is {status}. "
            f"Top payers need an approval at least {policy.enrollment_lead_days} days before go-live "
            f"so the first claims have a destination. This check is {when}, inside the "
            f"{policy.enrollment_blocking_within_days}-day blocking window."
        )
    if enrollment.top_payer:
        return (
            f"{enrollment.payer} is a top payer ({share}) and the enrollment is {status}. "
            f"This check is {when}: inside the {policy.enrollment_lead_days}-day lead time, "
            f"and not yet inside the {policy.enrollment_blocking_within_days}-day blocking window."
        )
    return (
        f"{enrollment.payer} is {share} and is not a top payer. The enrollment is {status}. "
        f"It is tracked so it is not forgotten. It does not hold the date. This check is {when}."
    )
