"""Snapshots used by the rule tests. A finished program, unless a test says otherwise."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from golive_watch.models import (
    Defect,
    DefectSeverity,
    DefectStatus,
    Enrollment,
    EnrollmentStatus,
    Interface,
    InterfaceStatus,
    Policy,
    Program,
    Snapshot,
    Workstream,
    WorkstreamStatus,
)

GO_LIVE = date(2026, 6, 15)
WEIGHTS = {
    "training": 20.0,
    "interfaces": 25.0,
    "conversion": 20.0,
    "enrollment": 15.0,
    "hardware": 10.0,
    "cutover": 10.0,
}


def on(days_before: int) -> date:
    return GO_LIVE - timedelta(days=days_before)


def make_policy(**changes) -> Policy:
    return replace(Policy(weights=dict(WEIGHTS)), **changes)


def workstream(workstream_id: str, **changes) -> Workstream:
    values = {
        "id": workstream_id,
        "name": workstream_id.replace("-", " ").title(),
        "owner": "Pat Example",
        "status": WorkstreamStatus.COMPLETE,
        "due": date(2026, 6, 20),
        "critical_path": True,
        "completion_pct": 100.0,
    }
    values.update(changes)
    return Workstream(**values)


def make_snapshot(
    *,
    as_of: date | None = None,
    workstreams: tuple[Workstream, ...] | None = None,
    defects: tuple[Defect, ...] = (),
    policy: Policy | None = None,
) -> Snapshot:
    return Snapshot(
        program=Program(
            name="Sableford Medical Group",
            product="Fieldnote",
            go_live=GO_LIVE,
            as_of=GO_LIVE - timedelta(days=30) if as_of is None else as_of,
            sites=("Sableford Harbor", "Sableford Mill", "Sableford Ridge"),
        ),
        policy=policy or make_policy(),
        workstreams=workstreams or tuple(workstream(item) for item in WEIGHTS),
        defects=defects,
    )


def replace_workstream(snapshot: Snapshot, workstream_id: str, **changes) -> Snapshot:
    current = snapshot.workstream(workstream_id)
    updated = replace(current, **changes)
    return replace(
        snapshot,
        workstreams=tuple(updated if item.id == workstream_id else item for item in snapshot.workstreams),
    )


def make_interface(**changes) -> Interface:
    values = {
        "id": "era-835",
        "name": "Remittance (835)",
        "kind": "X12 835",
        "critical": True,
        "status": InterfaceStatus.PASSED,
        "last_tested": date(2026, 5, 12),
        "notes": "",
    }
    values.update(changes)
    return Interface(**values)


def with_interface(snapshot: Snapshot, item: Interface, workstream_id: str = "interfaces") -> Snapshot:
    current = snapshot.workstream(workstream_id)
    return replace_workstream(snapshot, workstream_id, interfaces=current.interfaces + (item,))


def make_enrollment(**changes) -> Enrollment:
    values = {
        "id": "northwind",
        "payer": "Northwind Health Plan",
        "top_payer": True,
        "volume_pct": 34.0,
        "status": EnrollmentStatus.APPROVED,
    }
    values.update(changes)
    return Enrollment(**values)


def with_enrollment(snapshot: Snapshot, item: Enrollment, workstream_id: str = "enrollment") -> Snapshot:
    current = snapshot.workstream(workstream_id)
    return replace_workstream(snapshot, workstream_id, enrollments=current.enrollments + (item,))


def make_defect(**changes) -> Defect:
    values = {
        "id": "DEF-014",
        "title": "835 test file posts a service line twice when a CAS segment repeats",
        "severity": DefectSeverity.HIGH,
        "status": DefectStatus.OPEN,
        "workstream_id": "interfaces",
        "opened": date(2026, 5, 14),
        "owner": "Jordan Hale",
    }
    values.update(changes)
    return Defect(**values)
