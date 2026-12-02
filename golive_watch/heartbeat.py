"""Heartbeat file and the check that notices when the monitor itself goes quiet."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True)
class Heartbeat:
    checked_at: datetime
    flow: str
    snapshot_source: str
    as_of: date
    recommendation: str
    readiness_score: int


@dataclass(frozen=True)
class HeartbeatAssessment:
    healthy: bool
    message: str
    heartbeat: Heartbeat | None = None


def write_heartbeat(path: str | Path, heartbeat: Heartbeat) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "checked_at": heartbeat.checked_at.astimezone(UTC).isoformat(),
        "flow": heartbeat.flow,
        "snapshot_source": heartbeat.snapshot_source,
        "as_of": heartbeat.as_of.isoformat(),
        "recommendation": heartbeat.recommendation,
        "readiness_score": heartbeat.readiness_score,
    }
    destination.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def read_heartbeat(path: str | Path) -> Heartbeat:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    checked_at = datetime.fromisoformat(raw["checked_at"])
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=UTC)
    return Heartbeat(
        checked_at=checked_at.astimezone(UTC),
        flow=raw["flow"],
        snapshot_source=raw.get("snapshot_source", ""),
        as_of=date.fromisoformat(raw["as_of"]),
        recommendation=raw["recommendation"],
        readiness_score=int(raw["readiness_score"]),
    )


def assess_heartbeat(
    path: str | Path,
    *,
    now: datetime,
    max_age: timedelta,
    missing_ok: bool = False,
) -> HeartbeatAssessment:
    """Say whether the last successful check is recent enough.

    A missing file is a failure for the watchdog (the job should have run).
    The daily check itself passes missing_ok on the first run, before any
    heartbeat exists.
    """
    source = Path(path)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    if not source.exists():
        if missing_ok:
            return HeartbeatAssessment(True, "No heartbeat yet. This is the first check.")
        return HeartbeatAssessment(
            False,
            "The go-live monitor has no heartbeat on file. The daily check has not "
            "completed, or the heartbeat path is wrong.",
        )
    heartbeat = read_heartbeat(source)
    age = now - heartbeat.checked_at
    if age <= max_age:
        hours = max(age.total_seconds(), 0) / 3600
        return HeartbeatAssessment(
            True,
            (
                f"Heartbeat is current. Last check {heartbeat.checked_at:%Y-%m-%d %H:%M UTC} "
                f"({hours:.1f} hours ago): {heartbeat.recommendation}, readiness {heartbeat.readiness_score}."
            ),
            heartbeat,
        )
    hours = age.total_seconds() / 3600
    limit = max_age.total_seconds() / 3600
    return HeartbeatAssessment(
        False,
        (
            f"The go-live monitor last completed at {heartbeat.checked_at:%Y-%m-%d %H:%M UTC} "
            f"({hours:.1f} hours ago). A check is expected at least every {limit:.0f} hours. "
            f"The flow may have stopped, or it failed before it could write a heartbeat."
        ),
        heartbeat,
    )
