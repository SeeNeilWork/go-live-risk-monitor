from datetime import UTC, datetime, timedelta

from golive_watch.alerts import file_alert_url
from golive_watch.gate import evaluate_gate
from golive_watch.loaders import load_scenario
from golive_watch.models import Recommendation
from golive_watch.rules import run_rules
from golive_watch.run import run_check, run_scenario, run_watchdog
from golive_watch.view import build_view

ROOT_SCENARIO = "data/scenario"


def _story():
    return {item.days_to_go_live: item for item in load_scenario(ROOT_SCENARIO)}


def test_the_three_checkpoints_tell_one_story():
    story = _story()
    early = evaluate_gate(story[30], run_rules(story[30]))
    middle = evaluate_gate(story[14], run_rules(story[14]))
    late = evaluate_gate(story[3], run_rules(story[3]))

    assert early.recommendation == Recommendation.CONDITIONAL
    assert early.progress_score == 63
    assert early.readiness_score == 53

    assert middle.recommendation == Recommendation.HOLD
    assert middle.progress_score == 74
    assert middle.readiness_score == 49
    assert middle.penalty == 25
    assert middle.raw_penalty == 40
    assert len(middle.reasons) == 6

    assert late.recommendation == Recommendation.GO
    assert late.progress_score == 97
    assert late.readiness_score == 95
    assert "Appointment reminders" in late.summary
    assert "Lakeshore Advantage" in late.summary


def test_scenario_replay_alerts_on_change_only(tmp_path):
    urls = [file_alert_url(tmp_path / "alerts.jsonl")]
    results = run_scenario(
        ROOT_SCENARIO,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=tmp_path / "heartbeat.json",
        alert_urls=urls,
        now=datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    kinds = [[notice.kind for notice in result.notices] for result in results]
    assert kinds[0].count("new") == 3
    assert kinds[1].count("new") == 4
    assert kinds[1].count("upgrade") == 2
    assert kinds[1].count("escalation") == 1
    assert kinds[2].count("resolution") == 7
    assert "new" not in kinds[2]
    assert (tmp_path / "alerts.jsonl").read_text(encoding="utf-8").count("\n") == 17

    # The same ledger, replayed, treats the story as new again only when reset.
    # Without reset, T-3 is quiet because those clears were already sent.
    second = run_scenario(
        ROOT_SCENARIO,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=tmp_path / "heartbeat.json",
        alert_urls=urls,
        reset=False,
        now=datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    assert sum(len(result.notices) for result in second) > 0


def test_a_stale_heartbeat_is_reported_and_cleared_when_the_check_recovers(tmp_path):
    from golive_watch.heartbeat import Heartbeat, write_heartbeat

    heartbeat = tmp_path / "heartbeat.json"
    write_heartbeat(
        heartbeat,
        Heartbeat(
            checked_at=datetime(2026, 6, 1, 6, 0, tzinfo=UTC),
            flow="daily-readiness-check",
            snapshot_source="old",
            as_of=datetime(2026, 6, 1).date(),
            recommendation="conditional",
            readiness_score=53,
        ),
    )
    snapshot = load_scenario(ROOT_SCENARIO)[0]
    result = run_check(
        snapshot,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=heartbeat,
        alert_urls=[file_alert_url(tmp_path / "alerts.jsonl")],
        now=datetime(2026, 6, 3, 6, 0, tzinfo=UTC),
        max_age_hours=26,
    )
    kinds = [notice.kind for notice in result.notices if notice.fingerprint.startswith("monitor:")]
    assert kinds == ["new", "resolution"]


def test_watchdog_pages_once_and_clears_when_the_heartbeat_returns(tmp_path):
    heartbeat = tmp_path / "heartbeat.json"
    ledger = tmp_path / "ledger.json"
    urls = [file_alert_url(tmp_path / "alerts.jsonl")]
    now = datetime(2026, 6, 12, 8, 0, tzinfo=UTC)
    missing = run_watchdog(heartbeat_path=heartbeat, ledger_path=ledger, alert_urls=urls, now=now)
    assert missing.healthy is False
    assert len(missing.notices) == 1

    repeat = run_watchdog(
        heartbeat_path=heartbeat,
        ledger_path=ledger,
        alert_urls=urls,
        now=now + timedelta(hours=1),
    )
    assert repeat.notices == ()

    from golive_watch.heartbeat import Heartbeat, write_heartbeat

    write_heartbeat(
        heartbeat,
        Heartbeat(
            checked_at=now,
            flow="daily-readiness-check",
            snapshot_source="t03",
            as_of=now.date(),
            recommendation="go",
            readiness_score=95,
        ),
    )
    recovered = run_watchdog(
        heartbeat_path=heartbeat,
        ledger_path=ledger,
        alert_urls=urls,
        now=now + timedelta(hours=2),
    )
    assert recovered.healthy
    assert recovered.notices[0].kind == "resolution"


def test_dashboard_view_matches_the_hold_checkpoint():
    snapshot = _story()[14]
    findings = run_rules(snapshot)
    decision = evaluate_gate(snapshot, findings)
    view = build_view(snapshot, findings, decision)
    assert view.checkpoint == "T-14"
    assert view.recommendation == "hold"
    assert view.readiness_score == 49
    assert view.blocking_count == 6
    assert view.elapsed_pct == 53
    assert any(item.state == "overdue" and "Data conversion" in item.label for item in view.milestones)
    assert _story()[30] and build_view(_story()[30], run_rules(_story()[30]), evaluate_gate(_story()[30], run_rules(_story()[30]))).elapsed_pct == 0
    late = _story()[3]
    late_view = build_view(late, run_rules(late), evaluate_gate(late, run_rules(late)))
    assert late_view.elapsed_pct == 90
    assert late_view.blocking_count == 0
