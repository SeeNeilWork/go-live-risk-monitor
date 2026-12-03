"""Prefect flows. Calling one starts a local run and does not need Prefect Cloud.

The CLI commands `check`, `scenario`, and `watchdog` call the same functions
without starting Prefect. Use `flow` or `serve` when you want the orchestrator.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from prefect import flow, serve

from golive_watch.alerts import (
    Ledger,
    make_deliver,
    monitor_finding,
    resolve_alert_urls,
    sync_alerts,
)
from golive_watch.errors import DeliveryError
from golive_watch.run import load_and_check, run_watchdog

logger = logging.getLogger("golive_watch")


def notify_flow_failure(flow, flow_run, state) -> None:
    """Tell someone the check crashed or could not deliver its alerts.

    A missed run with no exception is the watchdog's job. If the channel itself
    is down, this alert may fail too, and that is logged. When every send in the
    run failed, the check did not refresh the heartbeat, so the watchdog still
    notices.
    """
    try:
        params = getattr(flow_run, "parameters", None) or {}
        urls = resolve_alert_urls(params.get("alert_urls"))
        ledger_path = params.get("ledger_path") or "var/alert-ledger.json"
        message = getattr(state, "message", None) or "The daily readiness check failed."
        ledger = Ledger.load(ledger_path)
        sync_alerts(
            [
                monitor_finding(
                    "The daily readiness check failed before it could finish. " + str(message)
                )
            ],
            ledger=ledger,
            as_of=datetime.now(UTC).date(),
            escalation_after_days=1,
            context_line="The daily check raised an error.",
            deliver=make_deliver(urls),
            resolve_missing=False,
        )
        ledger.save(ledger_path)
    except Exception:
        logger.exception("The monitor could not send its own failure alert.")


@flow(
    name="daily-readiness-check",
    description=(
        "Load a readiness snapshot, run the rules, send alerts only for something new, "
        "and write a heartbeat."
    ),
    on_failure=[notify_flow_failure],
    on_crashed=[notify_flow_failure],
)
def daily_readiness_check(
    snapshot_path: str,
    ledger_path: str = "var/alert-ledger.json",
    heartbeat_path: str = "var/heartbeat.json",
    alert_urls: list[str] | None = None,
    max_age_hours: float = 26,
) -> dict:
    from prefect import get_run_logger

    result = load_and_check(
        snapshot_path,
        ledger_path=ledger_path,
        heartbeat_path=heartbeat_path,
        alert_urls=alert_urls,
        max_age_hours=max_age_hours,
    )
    payload = result.as_dict()
    get_run_logger().info(
        "Readiness %s, call %s, alerts sent %s",
        payload["readiness_score"],
        payload["recommendation"],
        payload["alerts_sent"],
    )
    failures = payload["delivery_failures"]
    if failures:
        # Fail the run so Prefect shows it, `serve` records it, and the failure hook fires.
        raise DeliveryError(
            f"{len(failures)} alert(s) could not be delivered: {', '.join(failures)}. "
            f"Readiness {payload['readiness_score']}, call {payload['recommendation']}, "
            f"alerts sent {payload['alerts_sent']}. They will be retried on the next run."
        )
    return payload


@flow(
    name="monitor-watchdog",
    description="Alert if the daily readiness check has not completed recently.",
)
def monitor_watchdog(
    heartbeat_path: str = "var/heartbeat.json",
    ledger_path: str = "var/alert-ledger.json",
    alert_urls: list[str] | None = None,
    max_age_hours: float = 26,
) -> dict:
    result = run_watchdog(
        heartbeat_path=heartbeat_path,
        ledger_path=ledger_path,
        alert_urls=alert_urls,
        max_age_hours=max_age_hours,
    )
    return result.as_dict()


def serve_local(
    snapshot_path: str,
    *,
    ledger_path: str = "var/alert-ledger.json",
    heartbeat_path: str = "var/heartbeat.json",
    alert_urls: list[str] | None = None,
    max_age_hours: float = 26,
) -> None:
    """Run both schedules in this process until you stop it. No Prefect Cloud."""
    shared = {
        "ledger_path": ledger_path,
        "heartbeat_path": heartbeat_path,
        "alert_urls": alert_urls,
        "max_age_hours": max_age_hours,
    }
    serve(
        daily_readiness_check.to_deployment(
            name="daily-readiness-check",
            cron="0 6 * * *",
            parameters={"snapshot_path": snapshot_path, **shared},
        ),
        monitor_watchdog.to_deployment(
            name="monitor-watchdog",
            interval=3600,
            parameters=shared,
        ),
    )

