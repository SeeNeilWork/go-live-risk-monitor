import json
from pathlib import Path

from golive_watch.cli import main

ROOT = Path(__file__).parents[1]
T14 = ROOT / "data" / "scenario" / "t14.yaml"
T30 = ROOT / "data" / "scenario" / "t30.yaml"
T03 = ROOT / "data" / "scenario" / "t03.yaml"


def test_report_prints_the_hold_and_strict_exits(capsys):
    assert main(["report", str(T14)]) == 0
    text = capsys.readouterr().out
    assert "Call: HOLD" in text
    assert "Readiness: 49" in text
    assert "Training completion" in text
    assert "Alerts sent: 0" in text

    assert main(["report", str(T14), "--strict"]) == 2
    assert main(["report", str(T03), "--strict"]) == 0


def test_check_scenario_and_watchdog(tmp_path, capsys):
    ledger = tmp_path / "ledger.json"
    heartbeat = tmp_path / "heartbeat.json"
    alerts = tmp_path / "alerts.jsonl"
    assert (
        main(
            [
                "check",
                str(T30),
                "--ledger",
                str(ledger),
                "--heartbeat",
                str(heartbeat),
                "--alert-url",
                f"jsonl://local?file={alerts}&print=no",
            ]
        )
        == 0
    )
    report = capsys.readouterr().out
    assert "Call: CONDITIONAL" in report
    assert "Alerts sent: 3" in report
    assert heartbeat.exists()
    assert sum(1 for line in alerts.read_text().splitlines() if line.strip()) == 3

    code = main(["watchdog", "--heartbeat", str(heartbeat), "--ledger", str(ledger), "--max-age-hours", "26"])
    assert code == 0
    assert "Heartbeat is current" in capsys.readouterr().out

    missing = main(
        [
            "watchdog",
            "--heartbeat",
            str(tmp_path / "missing.json"),
            "--ledger",
            str(tmp_path / "other.json"),
            "--alert-url",
            f"jsonl://local?file={tmp_path / 'watch.jsonl'}&print=no",
        ]
    )
    assert missing == 2


def test_scenario_command_replays_the_checkpoints(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # The scenario command reads data/scenario relative to the cwd unless --dir is set.
    code = main(["scenario", "--dir", str(ROOT / "data" / "scenario"), "--echo"])
    assert code == 0
    text = capsys.readouterr().out
    assert "T-30" in text
    assert "hold" in text
    assert "3 new" in text
    assert "1 escalation" in text
    assert "7 cleared" in text
    assert (tmp_path / "var" / "scenario" / "alerts.jsonl").exists()


def test_export_csv_and_a_bad_path(tmp_path, capsys):
    dest = tmp_path / "csv"
    assert main(["export-csv", str(T30), str(dest)]) == 0
    assert (dest / "program.csv").exists()
    assert (dest / "interfaces.csv").exists()
    assert main(["report", str(tmp_path / "nope.yaml")]) == 1
    assert "No snapshot" in capsys.readouterr().err


def test_version(capsys):
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    assert "golive-watch" in capsys.readouterr().out


def test_alert_log_is_json(tmp_path):
    alerts = tmp_path / "alerts.jsonl"
    main(
        [
            "check",
            str(T14),
            "--ledger",
            str(tmp_path / "ledger.json"),
            "--heartbeat",
            str(tmp_path / "heartbeat.json"),
            "--alert-url",
            f"jsonl://local?file={alerts}&print=no",
        ]
    )
    rows = [json.loads(line) for line in alerts.read_text().splitlines()]
    titles = [row["title"] for row in rows]
    assert any(title.startswith("Risk —") for title in titles)
    assert all(row["body"] for row in rows)
