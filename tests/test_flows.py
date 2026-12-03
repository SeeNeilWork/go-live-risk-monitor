from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def prefect_server():
    from prefect.testing.utilities import prefect_test_harness

    with prefect_test_harness():
        yield


def test_failure_hook_sends_without_a_server(tmp_path):
    from golive_watch.alerts import file_alert_url
    from golive_watch.flows import notify_flow_failure

    class Run:
        parameters = {
            "alert_urls": [file_alert_url(tmp_path / "alerts.jsonl")],
            "ledger_path": str(tmp_path / "ledger.json"),
        }

    class State:
        message = "Snapshot file is missing."

    notify_flow_failure(None, Run(), State())
    text = (tmp_path / "alerts.jsonl").read_text(encoding="utf-8")
    assert "failed before it could finish" in text
    assert (tmp_path / "ledger.json").exists()


def test_daily_flow_runs_locally(prefect_server, tmp_path, monkeypatch):
    from golive_watch.alerts import file_alert_url

    # Run as if it were the day after the T-30 checkpoint, so the snapshot is fresh.
    monkeypatch.setattr("golive_watch.run._clock", lambda now: datetime(2026, 5, 17, 6, 0, tzinfo=UTC))
    from golive_watch.flows import daily_readiness_check

    payload = daily_readiness_check(
        snapshot_path=str(ROOT / "data" / "scenario" / "t30.yaml"),
        ledger_path=str(tmp_path / "ledger.json"),
        heartbeat_path=str(tmp_path / "heartbeat.json"),
        alert_urls=[file_alert_url(tmp_path / "alerts.jsonl")],
    )
    assert payload["recommendation"] == "conditional"
    assert payload["readiness_score"] == 53
    assert payload["alerts_sent"] == 3
    assert (tmp_path / "heartbeat.json").exists()


def test_failed_flow_invokes_the_hook(prefect_server, tmp_path):
    from golive_watch.alerts import file_alert_url
    from golive_watch.flows import daily_readiness_check

    alerts = tmp_path / "alerts.jsonl"
    with pytest.raises(Exception):
        daily_readiness_check(
            snapshot_path=str(tmp_path / "missing.yaml"),
            ledger_path=str(tmp_path / "ledger.json"),
            heartbeat_path=str(tmp_path / "heartbeat.json"),
            alert_urls=[file_alert_url(alerts)],
        )
    assert "failed before it could finish" in alerts.read_text(encoding="utf-8")


def test_serve_local_registers_both_schedules(monkeypatch):
    from golive_watch.flows import serve_local

    seen = {}

    def fake_serve(*deployments):
        seen["names"] = [item.name for item in deployments]

    monkeypatch.setattr("golive_watch.flows.serve", fake_serve)
    serve_local("data/scenario/t30.yaml", ledger_path="var/ledger.json", heartbeat_path="var/heartbeat.json")
    assert seen["names"] == ["daily-readiness-check", "monitor-watchdog"]
