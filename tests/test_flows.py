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
    assert payload["delivery_failures"] == []
    assert payload["heartbeat_written"] is True
    assert (tmp_path / "heartbeat.json").exists()


# Apprise accepts this URL, but the JSONL notifier has no file to write, so every send fails.
BROKEN_URL = "jsonl://local?print=no"


def test_failed_delivery_fails_the_flow_and_fires_the_hook(prefect_server, tmp_path, monkeypatch):
    from golive_watch.alerts import Ledger
    from golive_watch.flows import daily_readiness_check

    monkeypatch.setattr("golive_watch.run._clock", lambda now: datetime(2026, 5, 17, 6, 0, tzinfo=UTC))
    ledger = tmp_path / "ledger.json"
    heartbeat = tmp_path / "heartbeat.json"
    state = daily_readiness_check(
        snapshot_path=str(ROOT / "data" / "scenario" / "t30.yaml"),
        ledger_path=str(ledger),
        heartbeat_path=str(heartbeat),
        alert_urls=[BROKEN_URL],
        return_state=True,
    )
    assert state.is_failed()
    assert "could not be delivered" in (state.message or "")
    # The failure hook ran: it recorded the monitor alert in the ledger. Its own
    # send also fails on this URL, which it logs rather than raising.
    entries = Ledger.load(ledger).entries
    assert "monitor:daily-readiness-check" in entries
    # Every send failed, so the heartbeat was not written.
    assert not heartbeat.exists()


def test_failed_delivery_raises_when_called_directly(prefect_server, tmp_path, monkeypatch):
    from golive_watch.errors import DeliveryError
    from golive_watch.flows import daily_readiness_check

    monkeypatch.setattr("golive_watch.run._clock", lambda now: datetime(2026, 5, 17, 6, 0, tzinfo=UTC))
    with pytest.raises(DeliveryError, match="3 alert"):
        daily_readiness_check(
            snapshot_path=str(ROOT / "data" / "scenario" / "t30.yaml"),
            ledger_path=str(tmp_path / "ledger.json"),
            heartbeat_path=str(tmp_path / "heartbeat.json"),
            alert_urls=[BROKEN_URL],
        )


def test_flow_command_exits_1_on_delivery_failure(prefect_server, tmp_path, monkeypatch, capsys):
    from golive_watch.cli import main

    monkeypatch.setattr("golive_watch.run._clock", lambda now: datetime(2026, 5, 17, 6, 0, tzinfo=UTC))
    code = main(
        [
            "flow",
            str(ROOT / "data" / "scenario" / "t30.yaml"),
            "--ledger",
            str(tmp_path / "ledger.json"),
            "--heartbeat",
            str(tmp_path / "heartbeat.json"),
            "--alert-url",
            BROKEN_URL,
        ]
    )
    assert code == 1
    assert "could not be delivered" in capsys.readouterr().err


def test_heartbeat_is_not_refreshed_when_every_send_fails(tmp_path, capsys):
    from golive_watch.cli import main
    from golive_watch.heartbeat import Heartbeat, read_heartbeat, write_heartbeat
    from golive_watch.loaders import load_snapshot
    from golive_watch.run import run_check

    snapshot = load_snapshot(ROOT / "data" / "scenario" / "t30.yaml")
    heartbeat = tmp_path / "heartbeat.json"
    earlier = datetime(2026, 5, 16, 6, 0, tzinfo=UTC)
    write_heartbeat(
        heartbeat,
        Heartbeat(
            checked_at=earlier,
            flow="daily-readiness-check",
            snapshot_source="earlier",
            as_of=snapshot.program.as_of,
            recommendation="conditional",
            readiness_score=53,
        ),
    )
    result = run_check(
        snapshot,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=heartbeat,
        alert_urls=[BROKEN_URL],
        now=datetime(2026, 5, 17, 6, 0, tzinfo=UTC),
    )
    assert result.notices == ()
    assert len(result.delivery_failures) == 3
    assert result.heartbeat_written is False
    assert read_heartbeat(heartbeat).checked_at == earlier

    # The CLI `check` keeps exiting 1 on a delivery failure, and says why.
    code = main(
        [
            "check",
            str(ROOT / "data" / "scenario" / "t30.yaml"),
            "--ledger",
            str(tmp_path / "cli-ledger.json"),
            "--heartbeat",
            str(tmp_path / "cli-heartbeat.json"),
            "--alert-url",
            BROKEN_URL,
        ]
    )
    assert code == 1
    assert "Heartbeat not refreshed" in capsys.readouterr().out


def test_heartbeat_is_written_when_nothing_needed_sending(tmp_path):
    from golive_watch.run import run_check
    from tests.factories import make_snapshot

    snapshot = make_snapshot()
    result = run_check(
        snapshot,
        ledger_path=tmp_path / "ledger.json",
        heartbeat_path=tmp_path / "heartbeat.json",
        alert_urls=[BROKEN_URL],
        now=datetime.combine(snapshot.program.as_of, datetime.min.time(), tzinfo=UTC),
    )
    assert result.notices == ()
    assert result.delivery_failures == ()
    assert result.heartbeat_written is True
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
