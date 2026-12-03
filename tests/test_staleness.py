import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from golive_watch.alerts import file_alert_url
from golive_watch.errors import SnapshotError
from golive_watch.loaders import load_snapshot
from golive_watch.models import Recommendation, Severity
from golive_watch.rules import STALE_SNAPSHOT_FINGERPRINT, snapshot_staleness
from golive_watch.run import run_check, run_scenario
from tests.factories import make_policy, make_snapshot, on

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "data" / "scenario"
NOON = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _check(snapshot, tmp_path, today):
    return run_check(
        snapshot,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=tmp_path / "heartbeat.json",
        alert_urls=[file_alert_url(tmp_path / "alerts.jsonl")],
        now=datetime.combine(today, NOON.timetz()),
    )


def _alert_titles(tmp_path):
    path = tmp_path / "alerts.jsonl"
    if not path.exists():
        return []
    return [json.loads(line)["title"] for line in path.read_text(encoding="utf-8").splitlines()]


def test_staleness_boundary_is_inclusive_of_the_limit():
    snapshot = make_snapshot(as_of=on(20), policy=make_policy(snapshot_max_age_days=3))
    as_of = snapshot.program.as_of
    assert snapshot_staleness(snapshot, as_of) == []
    assert snapshot_staleness(snapshot, as_of + timedelta(days=3)) == []
    stale = snapshot_staleness(snapshot, as_of + timedelta(days=4))
    assert len(stale) == 1
    assert stale[0].severity == Severity.BLOCKING
    assert stale[0].fingerprint == STALE_SNAPSHOT_FINGERPRINT
    assert "4 days before today" in stale[0].explanation
    # A snapshot dated after today is not stale.
    assert snapshot_staleness(snapshot, as_of - timedelta(days=5)) == []


def test_a_fresh_snapshot_passes_without_a_stale_finding(tmp_path):
    snapshot = make_snapshot(as_of=on(20))
    result = _check(snapshot, tmp_path, snapshot.program.as_of + timedelta(days=1))
    assert result.findings == ()
    assert result.decision.recommendation == Recommendation.GO
    assert result.notices == ()


def test_exactly_at_the_limit_is_not_stale(tmp_path):
    snapshot = make_snapshot(as_of=on(20))
    result = _check(snapshot, tmp_path, snapshot.program.as_of + timedelta(days=3))
    assert result.findings == ()
    assert result.decision.recommendation == Recommendation.GO


def test_a_stale_snapshot_blocks_alerts_once_escalates_and_clears(tmp_path):
    snapshot = make_snapshot(as_of=on(40), policy=make_policy(escalation_after_days=14))
    first_day = snapshot.program.as_of + timedelta(days=4)
    first = _check(snapshot, tmp_path, first_day)
    assert [item.fingerprint for item in first.findings] == [STALE_SNAPSHOT_FINGERPRINT]
    assert first.decision.recommendation == Recommendation.HOLD
    assert [(n.kind, n.fingerprint) for n in first.notices] == [("new", STALE_SNAPSHOT_FINGERPRINT)]
    assert _alert_titles(tmp_path) == ["Risk — Snapshot is stale"]

    # The next day, same file: deduped, no new page.
    again = _check(snapshot, tmp_path, first_day + timedelta(days=1))
    assert again.notices == ()

    # Still nobody has updated it two weeks later: one escalation. (The gap in
    # daily runs also trips the heartbeat monitor, which is a separate entry.)
    later = _check(snapshot, tmp_path, first_day + timedelta(days=14))
    assert _stale_kinds(later) == ["escalation"]
    assert _stale_kinds(_check(snapshot, tmp_path, first_day + timedelta(days=15))) == []

    # A fresh snapshot clears it once.
    fresh = make_snapshot(as_of=first_day + timedelta(days=16), policy=make_policy(escalation_after_days=14))
    cleared = _check(fresh, tmp_path, fresh.program.as_of)
    assert _stale_kinds(cleared) == ["resolution"]
    assert "Cleared — Snapshot is stale" in _alert_titles(tmp_path)
    assert _stale_kinds(_check(fresh, tmp_path, fresh.program.as_of)) == []


def _stale_kinds(result):
    return [n.kind for n in result.notices if n.fingerprint == STALE_SNAPSHOT_FINGERPRINT]


def test_scenario_replay_uses_each_checkpoint_date_and_is_never_stale(tmp_path):
    results = run_scenario(
        SCENARIO,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=tmp_path / "heartbeat.json",
        alert_urls=[file_alert_url(tmp_path / "alerts.jsonl")],
        now=datetime(2027, 1, 1, tzinfo=UTC),
    )
    for result in results:
        assert all(item.fingerprint != STALE_SNAPSHOT_FINGERPRINT for item in result.findings)


def test_policy_snapshot_max_age_days_is_optional_and_validated(tmp_path):
    original = (SCENARIO / "t30.yaml").read_text(encoding="utf-8")
    assert "snapshot_max_age_days" not in original
    assert load_snapshot(SCENARIO / "t30.yaml").policy.snapshot_max_age_days == 3

    anchor = "  escalation_after_days:"
    assert anchor in original

    names = iter(range(100))

    def with_limit(value: str) -> Path:
        path = tmp_path / f"limit-{next(names)}.yaml"
        path.write_text(
            original.replace(anchor, f"  snapshot_max_age_days: {value}\n{anchor}", 1),
            encoding="utf-8",
        )
        return path

    assert load_snapshot(with_limit("7")).policy.snapshot_max_age_days == 7
    assert load_snapshot(with_limit("0")).policy.snapshot_max_age_days == 0
    with pytest.raises(SnapshotError, match="snapshot_max_age_days cannot be negative"):
        load_snapshot(with_limit("-1"))
    with pytest.raises(SnapshotError, match="snapshot_max_age_days needs a number"):
        load_snapshot(with_limit("soon"))
    with pytest.raises(SnapshotError, match="snapshot_max_age_days needs a whole number"):
        load_snapshot(with_limit("2.5"))


def test_csv_program_file_accepts_the_new_policy_key(tmp_path):
    from golive_watch.serialize import write_csv

    snapshot = load_snapshot(SCENARIO / "t30.yaml")
    write_csv(snapshot, tmp_path)
    text = (tmp_path / "program.csv").read_text(encoding="utf-8")
    assert "snapshot_max_age_days,3" in text
    (tmp_path / "program.csv").write_text(
        text.replace("snapshot_max_age_days,3", "snapshot_max_age_days,5"), encoding="utf-8"
    )
    assert load_snapshot(tmp_path).policy.snapshot_max_age_days == 5


def test_today_defaults_to_the_clock_date(tmp_path):
    snapshot = make_snapshot(as_of=date(2026, 5, 1))
    stale = run_check(
        snapshot,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=tmp_path / "heartbeat.json",
        alert_urls=[file_alert_url(tmp_path / "alerts.jsonl")],
        now=datetime(2026, 5, 10, 6, 0, tzinfo=UTC),
    )
    assert stale.findings[0].fingerprint == STALE_SNAPSHOT_FINGERPRINT
    overridden = run_check(
        snapshot,
        ledger_path=tmp_path / "ledger2.json",
        heartbeat_path=tmp_path / "heartbeat2.json",
        alert_urls=[file_alert_url(tmp_path / "alerts2.jsonl")],
        now=datetime(2026, 5, 10, 6, 0, tzinfo=UTC),
        today=date(2026, 5, 2),
    )
    assert overridden.findings == ()
