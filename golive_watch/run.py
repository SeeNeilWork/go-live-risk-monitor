"""Run one check or one watchdog pass. Prefect calls these; so does the CLI."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from golive_watch.alerts import (
    MONITOR_FINGERPRINT,
    AlertBatch,
    Ledger,
    Notice,
    context_line,
    make_deliver,
    monitor_finding,
    resolve_alert_urls,
    resolve_if_open,
    sync_alerts,
    truncate_jsonl,
)
from golive_watch.gate import evaluate_gate
from golive_watch.heartbeat import Heartbeat, assess_heartbeat, write_heartbeat
from golive_watch.loaders import load_scenario, load_snapshot
from golive_watch.models import Finding, GateDecision, Snapshot
from golive_watch.rules import STALE_SNAPSHOT_FINGERPRINT, run_rules, snapshot_staleness

DAILY_FLOW = "daily-readiness-check"
DEFAULT_MAX_AGE_HOURS = 26


@dataclass
class CheckResult:
    snapshot: Snapshot
    findings: tuple[Finding, ...]
    decision: GateDecision
    notices: tuple[Notice, ...]
    delivery_failures: tuple[str, ...]
    heartbeat_written: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "as_of": self.snapshot.program.as_of.isoformat(),
            "days_to_go_live": self.snapshot.days_to_go_live,
            "readiness_score": self.decision.readiness_score,
            "progress_score": self.decision.progress_score,
            "penalty": self.decision.penalty,
            "recommendation": self.decision.recommendation.value,
            "findings": len(self.findings),
            "alerts_sent": len(self.notices),
            "delivery_failures": list(self.delivery_failures),
            "heartbeat_written": self.heartbeat_written,
        }


@dataclass
class WatchdogResult:
    healthy: bool
    message: str
    notices: tuple[Notice, ...]
    delivery_failures: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "healthy": self.healthy,
            "message": self.message,
            "alerts_sent": len(self.notices),
            "delivery_failures": list(self.delivery_failures),
        }


def run_check(
    snapshot: Snapshot,
    *,
    ledger_path: str | Path,
    heartbeat_path: str | Path,
    alert_urls: list[str] | None = None,
    now: datetime | None = None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    echo: bool = False,
    today: date | None = None,
) -> CheckResult:
    """Apply the rules, send only what is new, and write a heartbeat on success.

    `today` is the date the snapshot is compared against for staleness. It
    defaults to the UTC date of `now`. The scenario replay passes each
    checkpoint's own date, so a replay is never reported as stale.
    """
    clock = _clock(now)
    urls = resolve_alert_urls(alert_urls, echo=echo)
    deliver = make_deliver(urls)
    ledger = Ledger.load(ledger_path)
    notices: list[Notice] = []
    failures: list[str] = []

    stale = assess_heartbeat(
        heartbeat_path,
        now=clock,
        max_age=timedelta(hours=max_age_hours),
        missing_ok=True,
    )
    if not stale.healthy:
        batch = sync_alerts(
            [monitor_finding(stale.message)],
            ledger=ledger,
            as_of=clock.date(),
            escalation_after_days=1,
            context_line="Daily check found a stale heartbeat before this run.",
            deliver=deliver,
            resolve_missing=False,
        )
        _collect(batch, notices, failures)

    check_day = today if today is not None else clock.date()
    stale_findings = snapshot_staleness(snapshot, check_day)
    rule_findings = run_rules(snapshot)
    findings = [*stale_findings, *rule_findings]
    decision = evaluate_gate(snapshot, findings)
    line = context_line(snapshot, decision)
    # The staleness finding is dated by today, not by the snapshot, so a file that
    # stays stale still escalates. It is cleared here once the snapshot is fresh.
    if stale_findings:
        batch = sync_alerts(
            stale_findings,
            ledger=ledger,
            as_of=check_day,
            escalation_after_days=snapshot.policy.escalation_after_days,
            context_line=line,
            deliver=deliver,
            resolve_missing=False,
        )
    else:
        batch = resolve_if_open(
            ledger,
            fingerprint=STALE_SNAPSHOT_FINGERPRINT,
            as_of=check_day,
            context_line=line,
            deliver=deliver,
        )
    _collect(batch, notices, failures)

    batch = sync_alerts(
        rule_findings,
        ledger=ledger,
        as_of=snapshot.program.as_of,
        escalation_after_days=snapshot.policy.escalation_after_days,
        context_line=line,
        deliver=deliver,
        resolve_missing=True,
    )
    _collect(batch, notices, failures)

    # If sends were attempted and none got through, the alert channel is down.
    # Do not report the monitor as healthy; leave the old heartbeat so the
    # watchdog notices. A run with nothing to send is unaffected.
    all_sends_failed = bool(failures) and not notices
    if not all_sends_failed:
        write_heartbeat(
            heartbeat_path,
            Heartbeat(
                checked_at=clock,
                flow=DAILY_FLOW,
                snapshot_source=snapshot.source,
                as_of=snapshot.program.as_of,
                recommendation=decision.recommendation.value,
                readiness_score=decision.readiness_score,
            ),
        )
        cleared = resolve_if_open(
            ledger,
            fingerprint=MONITOR_FINGERPRINT,
            as_of=clock.date(),
            context_line="The daily check completed and wrote a new heartbeat.",
            deliver=deliver,
        )
        _collect(cleared, notices, failures)
    ledger.save(ledger_path)
    return CheckResult(
        snapshot=snapshot,
        findings=tuple(findings),
        decision=decision,
        notices=tuple(notices),
        delivery_failures=tuple(failures),
        heartbeat_written=not all_sends_failed,
    )


def run_watchdog(
    *,
    heartbeat_path: str | Path,
    ledger_path: str | Path,
    alert_urls: list[str] | None = None,
    now: datetime | None = None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    echo: bool = False,
) -> WatchdogResult:
    """Alert when the daily check has not succeeded recently. Stay quiet when it has."""
    clock = _clock(now)
    urls = resolve_alert_urls(alert_urls, echo=echo)
    deliver = make_deliver(urls)
    ledger = Ledger.load(ledger_path)
    assessment = assess_heartbeat(
        heartbeat_path,
        now=clock,
        max_age=timedelta(hours=max_age_hours),
        missing_ok=False,
    )
    if assessment.healthy:
        batch = resolve_if_open(
            ledger,
            fingerprint=MONITOR_FINGERPRINT,
            as_of=clock.date(),
            context_line="Watchdog found a current heartbeat.",
            deliver=deliver,
        )
    else:
        batch = sync_alerts(
            [monitor_finding(assessment.message)],
            ledger=ledger,
            as_of=clock.date(),
            escalation_after_days=1,
            context_line="Watchdog",
            deliver=deliver,
            resolve_missing=False,
        )
    ledger.save(ledger_path)
    return WatchdogResult(
        healthy=assessment.healthy,
        message=assessment.message,
        notices=tuple(batch.sent),
        delivery_failures=tuple(batch.delivery_failures),
    )


def run_scenario(
    directory: str | Path,
    *,
    ledger_path: str | Path,
    heartbeat_path: str | Path,
    alert_urls: list[str] | None = None,
    now: datetime | None = None,
    reset: bool = True,
    echo: bool = False,
) -> list[CheckResult]:
    """Replay every snapshot in date order against one ledger."""
    urls = resolve_alert_urls(alert_urls, echo=echo)
    ledger = Path(ledger_path)
    if reset:
        if ledger.exists():
            ledger.unlink()
        truncate_jsonl(urls)
    clock = _clock(now)
    results = []
    for snapshot in load_scenario(directory):
        results.append(
            run_check(
                snapshot,
                ledger_path=ledger,
                heartbeat_path=heartbeat_path,
                alert_urls=urls,
                now=clock,
                echo=False,
                today=snapshot.program.as_of,
            )
        )
    return results


def load_and_check(path: str | Path, **kwargs) -> CheckResult:
    return run_check(load_snapshot(path), **kwargs)


def _clock(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _collect(batch: AlertBatch, notices: list[Notice], failures: list[str]) -> None:
    notices.extend(batch.sent)
    failures.extend(batch.delivery_failures)
