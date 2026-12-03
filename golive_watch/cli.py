"""Command line. `check` and `scenario` do not start Prefect. `flow` and `serve` do."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from golive_watch import __version__
from golive_watch.errors import DeliveryError, SnapshotError
from golive_watch.gate import evaluate_gate
from golive_watch.loaders import load_snapshot
from golive_watch.report import format_brief, format_report
from golive_watch.rules import run_rules
from golive_watch.run import CheckResult, load_and_check, run_scenario, run_watchdog
from golive_watch.serialize import write_csv

SCENARIO_DIR = Path("data/scenario")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except SnapshotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="golive-watch",
        description="Go-live risk monitor. Alerts only when a rule says something needs attention.",
    )
    parser.add_argument("--version", action="version", version=f"golive-watch {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    report = sub.add_parser("report", help="Print the go/no-go call. Does not send alerts.")
    report.add_argument("snapshot")
    report.add_argument("--strict", action="store_true", help="Exit 2 when the call is hold.")
    report.set_defaults(handler=_report)

    check = sub.add_parser("check", help="Run the rules, send exception alerts, and write a heartbeat.")
    _add_runtime_args(check)
    check.add_argument("snapshot")
    check.add_argument("--strict", action="store_true", help="Exit 2 when the call is hold.")
    check.add_argument("--echo", action="store_true", help="Also print each alert.")
    check.set_defaults(handler=_check)

    scenario = sub.add_parser("scenario", help="Replay the saved checkpoints in order, on a fresh ledger.")
    scenario.add_argument("--dir", default=str(SCENARIO_DIR))
    scenario.add_argument("--ledger", default="var/scenario/ledger.json")
    scenario.add_argument("--heartbeat", default="var/scenario/heartbeat.json")
    scenario.add_argument("--alert-url", action="append", dest="alert_urls")
    scenario.add_argument("--echo", action="store_true")
    scenario.add_argument("--keep-ledger", action="store_true", help="Do not reset the ledger first.")
    scenario.set_defaults(handler=_scenario)

    flow = sub.add_parser("flow", help="Run the daily check as a local Prefect flow. No Prefect Cloud.")
    _add_runtime_args(flow)
    flow.add_argument("snapshot")
    flow.add_argument("--strict", action="store_true")
    flow.set_defaults(handler=_flow)

    watchdog = sub.add_parser("watchdog", help="Alert if the daily check has not completed recently.")
    watchdog.add_argument("--heartbeat", default="var/heartbeat.json")
    watchdog.add_argument("--ledger", default="var/alert-ledger.json")
    watchdog.add_argument("--alert-url", action="append", dest="alert_urls")
    watchdog.add_argument("--max-age-hours", type=float, default=26)
    watchdog.add_argument("--echo", action="store_true")
    watchdog.set_defaults(handler=_watchdog)

    serve = sub.add_parser("serve", help="Schedule the daily check and the watchdog on this machine. Blocks.")
    _add_runtime_args(serve)
    serve.add_argument("snapshot")
    serve.set_defaults(handler=_serve)

    export = sub.add_parser("export-csv", help="Write a YAML snapshot as a CSV directory.")
    export.add_argument("snapshot")
    export.add_argument("dest")
    export.set_defaults(handler=_export)
    return parser


def _add_runtime_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ledger", default="var/alert-ledger.json")
    parser.add_argument("--heartbeat", default="var/heartbeat.json")
    parser.add_argument("--alert-url", action="append", dest="alert_urls")
    parser.add_argument("--max-age-hours", type=float, default=26)


def _report(args: argparse.Namespace) -> int:
    snapshot = load_snapshot(args.snapshot)
    findings = run_rules(snapshot)
    decision = evaluate_gate(snapshot, findings)
    result = CheckResult(snapshot, tuple(findings), decision, (), ())
    print(format_report(result), end="")
    return _exit_for(decision.recommendation.value, args.strict)


def _check(args: argparse.Namespace) -> int:
    result = load_and_check(
        args.snapshot,
        ledger_path=args.ledger,
        heartbeat_path=args.heartbeat,
        alert_urls=args.alert_urls,
        max_age_hours=args.max_age_hours,
        echo=args.echo,
    )
    print(format_report(result), end="")
    if result.delivery_failures:
        return 1
    return _exit_for(result.decision.recommendation.value, args.strict)


def _scenario(args: argparse.Namespace) -> int:
    from golive_watch.alerts import file_alert_url

    urls = args.alert_urls
    alert_note = "using the URL you passed"
    if urls is None:
        alert_path = Path("var/scenario/alerts.jsonl")
        urls = [file_alert_url(alert_path, echo=args.echo)]
        alert_note = str(alert_path)
    results = run_scenario(
        args.dir,
        ledger_path=args.ledger,
        heartbeat_path=args.heartbeat,
        alert_urls=urls,
        reset=not args.keep_ledger,
        echo=False,
    )
    print(format_brief(results), end="")
    print(f"Ledger: {args.ledger}")
    print(f"Heartbeat: {args.heartbeat}")
    print(f"Alerts: {alert_note}")
    return 0


def _flow(args: argparse.Namespace) -> int:
    from golive_watch.flows import daily_readiness_check

    try:
        payload = daily_readiness_check(
            snapshot_path=args.snapshot,
            ledger_path=args.ledger,
            heartbeat_path=args.heartbeat,
            alert_urls=args.alert_urls,
            max_age_hours=args.max_age_hours,
        )
    except DeliveryError as exc:
        # The flow run is marked failed in Prefect. The message carries the summary.
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"Readiness {payload['readiness_score']} · {payload['recommendation']} · "
        f"alerts sent {payload['alerts_sent']}"
    )
    return _exit_for(str(payload["recommendation"]), args.strict)


def _watchdog(args: argparse.Namespace) -> int:
    result = run_watchdog(
        heartbeat_path=args.heartbeat,
        ledger_path=args.ledger,
        alert_urls=args.alert_urls,
        max_age_hours=args.max_age_hours,
        echo=args.echo,
    )
    print(result.message)
    if result.notices:
        for notice in result.notices:
            print(notice.title)
    if result.delivery_failures:
        return 1
    return 0 if result.healthy else 2


def _serve(args: argparse.Namespace) -> int:
    from golive_watch.flows import serve_local

    load_snapshot(args.snapshot)
    serve_local(
        args.snapshot,
        ledger_path=args.ledger,
        heartbeat_path=args.heartbeat,
        alert_urls=args.alert_urls,
        max_age_hours=args.max_age_hours,
    )
    return 0


def _export(args: argparse.Namespace) -> int:
    snapshot = load_snapshot(args.snapshot)
    folder = write_csv(snapshot, args.dest)
    print(f"Wrote {folder}")
    return 0


def _exit_for(recommendation: str, strict: bool) -> int:
    if strict and recommendation == "hold":
        return 2
    return 0
