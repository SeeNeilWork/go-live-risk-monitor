from datetime import UTC, datetime, timedelta
from pathlib import Path

from golive_watch.heartbeat import Heartbeat, assess_heartbeat, read_heartbeat, write_heartbeat


def test_heartbeat_round_trip_and_the_age_check(tmp_path: Path):
    path = tmp_path / "heartbeat.json"
    written = Heartbeat(
        checked_at=datetime(2026, 6, 1, 6, 0, tzinfo=UTC),
        flow="daily-readiness-check",
        snapshot_source="data/scenario/t14.yaml",
        as_of=datetime(2026, 6, 1).date(),
        recommendation="hold",
        readiness_score=49,
    )
    write_heartbeat(path, written)
    loaded = read_heartbeat(path)
    assert loaded.recommendation == "hold"
    assert loaded.readiness_score == 49

    fresh = assess_heartbeat(
        path,
        now=written.checked_at + timedelta(hours=2),
        max_age=timedelta(hours=26),
    )
    assert fresh.healthy

    stale = assess_heartbeat(
        path,
        now=written.checked_at + timedelta(hours=30),
        max_age=timedelta(hours=26),
    )
    assert not stale.healthy
    assert "30.0 hours ago" in stale.message

    missing = tmp_path / "absent.json"
    assert assess_heartbeat(missing, now=written.checked_at, max_age=timedelta(hours=26), missing_ok=True).healthy
    down = assess_heartbeat(missing, now=written.checked_at, max_age=timedelta(hours=26))
    assert not down.healthy
    assert "no heartbeat" in down.message


def test_naive_clock_is_treated_as_utc(tmp_path: Path):
    path = tmp_path / "heartbeat.json"
    write_heartbeat(
        path,
        Heartbeat(
            checked_at=datetime(2026, 6, 1, 6, 0, tzinfo=UTC),
            flow="daily-readiness-check",
            snapshot_source="",
            as_of=datetime(2026, 6, 1).date(),
            recommendation="go",
            readiness_score=95,
        ),
    )
    result = assess_heartbeat(
        path,
        now=datetime(2026, 6, 1, 8, 0),
        max_age=timedelta(hours=26),
    )
    assert result.healthy
