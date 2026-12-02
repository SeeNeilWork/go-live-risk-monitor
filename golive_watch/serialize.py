"""Write a snapshot back out as the CSV directory the loader reads."""

from __future__ import annotations

import csv
from pathlib import Path

from golive_watch.loaders import POLICY_FIELDS
from golive_watch.models import Snapshot


def write_csv(snapshot: Snapshot, directory: str | Path) -> Path:
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    _write_program(folder / "program.csv", snapshot)
    _write_workstreams(folder / "workstreams.csv", snapshot)
    _write_interfaces(folder / "interfaces.csv", snapshot)
    _write_enrollments(folder / "enrollments.csv", snapshot)
    _write_defects(folder / "defects.csv", snapshot)
    return folder


def _write_program(path: Path, snapshot: Snapshot) -> None:
    program = snapshot.program
    policy = snapshot.policy
    rows = [
        ("name", program.name),
        ("product", program.product),
        ("summary", program.summary),
        ("go_live", program.go_live.isoformat()),
        ("as_of", program.as_of.isoformat()),
        ("sites", "|".join(program.sites)),
    ]
    for name in POLICY_FIELDS:
        value = getattr(policy, name)
        rows.append((name, _number(value)))
    for workstream_id in sorted(policy.weights):
        rows.append((f"weight_{workstream_id}", _number(policy.weights[workstream_id])))
    _write(path, ("key", "value"), rows)


def _write_workstreams(path: Path, snapshot: Snapshot) -> None:
    rows = []
    for item in snapshot.workstreams:
        rows.append(
            (
                item.id,
                item.name,
                item.owner,
                item.status.value,
                item.due.isoformat(),
                _bool(item.critical_path),
                _number(item.completion_pct),
                "|".join(item.dependencies),
                "" if item.staff_required is None else str(item.staff_required),
                "" if item.staff_complete is None else str(item.staff_complete),
                item.note,
            )
        )
    _write(
        path,
        (
            "id",
            "name",
            "owner",
            "status",
            "due",
            "critical_path",
            "completion_pct",
            "dependencies",
            "staff_required",
            "staff_complete",
            "note",
        ),
        rows,
    )


def _write_interfaces(path: Path, snapshot: Snapshot) -> None:
    rows = []
    for workstream, interface in snapshot.interfaces():
        rows.append(
            (
                interface.id,
                workstream.id,
                interface.name,
                interface.kind,
                _bool(interface.critical),
                interface.status.value,
                interface.last_tested.isoformat() if interface.last_tested else "",
                interface.notes,
            )
        )
    _write(
        path,
        ("id", "workstream_id", "name", "kind", "critical", "status", "last_tested", "notes"),
        rows,
    )


def _write_enrollments(path: Path, snapshot: Snapshot) -> None:
    rows = []
    for workstream, enrollment in snapshot.enrollments():
        rows.append(
            (
                enrollment.id,
                workstream.id,
                enrollment.payer,
                _bool(enrollment.top_payer),
                _number(enrollment.volume_pct),
                enrollment.status.value,
            )
        )
    _write(
        path,
        ("id", "workstream_id", "payer", "top_payer", "volume_pct", "status"),
        rows,
    )


def _write_defects(path: Path, snapshot: Snapshot) -> None:
    rows = [
        (
            item.id,
            item.title,
            item.severity.value,
            item.status.value,
            item.workstream_id,
            item.opened.isoformat(),
            item.owner,
        )
        for item in snapshot.defects
    ]
    _write(path, ("id", "title", "severity", "status", "workstream_id", "opened", "owner"), rows)


def _write(path: Path, header: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return str(value)
