"""Exception-only alerts through Apprise, with dedupe and one escalation."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import apprise
from apprise import NotifyType
from apprise.decorators import notify

from golive_watch.errors import SnapshotError
from golive_watch.models import (
    ALERT_MIN_RANK,
    SEVERITY_RANK,
    Finding,
    GateDecision,
    Severity,
    Snapshot,
)
from golive_watch.rules import STALE_SNAPSHOT_RULE_ID
from golive_watch.text import days_phrase, format_date

MONITOR_RULE_ID = "monitor"
MONITOR_ENTITY_ID = "daily-readiness-check"
MONITOR_FINGERPRINT = f"{MONITOR_RULE_ID}:{MONITOR_ENTITY_ID}"
MONITOR_ESCALATION_DAYS = 1

# Findings the caller opens and clears itself. A rules sync that does not list
# them must not mark them cleared.
SELF_MANAGED_RULE_IDS = frozenset({MONITOR_RULE_ID, STALE_SNAPSHOT_RULE_ID})

_PLUGIN_READY = False


def register_file_notifier() -> None:
    """Register the demo notifier. Any other Apprise URL is left to Apprise itself."""
    global _PLUGIN_READY
    if _PLUGIN_READY:
        return

    @notify(on="jsonl", name="JSONL file")
    def _send_jsonl(body, title, notify_type, meta, **kwargs):
        query = meta.get("qsd") or {}
        raw_path = query.get("file")
        if not raw_path:
            return False
        path = Path(unquote(raw_path))
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "title": title,
            "body": body,
            "notify_type": str(getattr(notify_type, "value", notify_type)),
        }
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        if str(query.get("print", "no")).lower() in {"1", "yes", "true", "y"}:
            print(f"\n--- {title}\n{body}\n")
        return True

    _PLUGIN_READY = True


def file_alert_url(path: str | Path, *, echo: bool = False) -> str:
    resolved = Path(path).expanduser().resolve()
    flag = "yes" if echo else "no"
    return f"jsonl://local?file={quote(str(resolved), safe='/')}&print={flag}"


def resolve_alert_urls(alert_urls: list[str] | None, *, echo: bool = False) -> list[str]:
    if alert_urls:
        return list(alert_urls)
    return [file_alert_url(Path("var/alerts.jsonl"), echo=echo)]


def make_deliver(urls: list[str]) -> Callable[[Notice], bool]:
    register_file_notifier()
    if not urls:
        raise SnapshotError("No alert URL configured.")
    dispatcher = apprise.Apprise()
    for url in urls:
        if not dispatcher.add(url):
            raise SnapshotError(f"Apprise did not accept the alert URL {url!r}.")

    def deliver(notice: Notice) -> bool:
        result = dispatcher.notify(
            body=notice.body,
            title=notice.title,
            notify_type=_notify_type(notice),
        )
        return bool(result)

    return deliver


@dataclass
class LedgerEntry:
    fingerprint: str
    rule_id: str
    entity_id: str
    title: str
    first_seen: date
    last_seen: date
    last_severity: str
    alerted: bool = False
    escalated: bool = False
    resolved_on: date | None = None
    last_alerted: date | None = None


class Ledger:
    def __init__(self, entries: dict[str, LedgerEntry] | None = None) -> None:
        self.entries = entries or {}

    @classmethod
    def load(cls, path: str | Path) -> Ledger:
        source = Path(path)
        if not source.exists():
            return cls()
        raw = json.loads(source.read_text(encoding="utf-8"))
        entries: dict[str, LedgerEntry] = {}
        for item in raw.get("entries", []):
            entry = LedgerEntry(
                fingerprint=item["fingerprint"],
                rule_id=item["rule_id"],
                entity_id=item["entity_id"],
                title=item["title"],
                first_seen=date.fromisoformat(item["first_seen"]),
                last_seen=date.fromisoformat(item["last_seen"]),
                last_severity=item["last_severity"],
                alerted=bool(item.get("alerted", False)),
                escalated=bool(item.get("escalated", False)),
                resolved_on=date.fromisoformat(item["resolved_on"]) if item.get("resolved_on") else None,
                last_alerted=date.fromisoformat(item["last_alerted"]) if item.get("last_alerted") else None,
            )
            entries[entry.fingerprint] = entry
        return cls(entries)

    def save(self, path: str | Path) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        entries = []
        for fingerprint in sorted(self.entries):
            item = self.entries[fingerprint]
            entries.append(
                {
                    "fingerprint": item.fingerprint,
                    "rule_id": item.rule_id,
                    "entity_id": item.entity_id,
                    "title": item.title,
                    "first_seen": item.first_seen.isoformat(),
                    "last_seen": item.last_seen.isoformat(),
                    "last_severity": item.last_severity,
                    "alerted": item.alerted,
                    "escalated": item.escalated,
                    "resolved_on": item.resolved_on.isoformat() if item.resolved_on else None,
                    "last_alerted": item.last_alerted.isoformat() if item.last_alerted else None,
                }
            )
        destination.write_text(json.dumps({"entries": entries}, indent=2) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class Notice:
    kind: str
    fingerprint: str
    title: str
    body: str
    severity: str


@dataclass
class AlertBatch:
    sent: list[Notice]
    delivery_failures: list[str]

    def __iter__(self):
        return iter(self.sent)


def monitor_finding(message: str) -> Finding:
    return Finding(
        rule_id=MONITOR_RULE_ID,
        severity=Severity.BLOCKING,
        workstream_id="monitor",
        entity_id=MONITOR_ENTITY_ID,
        title="Go-live monitor is not completing",
        explanation=message,
        next_step=(
            "Check the machine that runs the schedule, the Prefect flow run, and the heartbeat "
            "file. Then run a local check so the heartbeat is written again."
        ),
    )


def sync_alerts(
    findings: list[Finding],
    *,
    ledger: Ledger,
    as_of: date,
    escalation_after_days: int,
    context_line: str,
    deliver: Callable[[Notice], bool],
    resolve_missing: bool,
) -> AlertBatch:
    """Send only new, raised, or escalated findings. Optionally clear ones that ended."""
    sent: list[Notice] = []
    failures: list[str] = []
    current = {finding.fingerprint: finding for finding in findings}
    for finding in findings:
        notice = _sync_one(
            finding,
            ledger=ledger,
            as_of=as_of,
            escalation_after_days=escalation_after_days,
            context_line=context_line,
            deliver=deliver,
            failures=failures,
        )
        if notice is not None:
            sent.append(notice)
    if resolve_missing:
        for fingerprint, entry in list(ledger.entries.items()):
            if entry.rule_id in SELF_MANAGED_RULE_IDS or entry.resolved_on is not None:
                continue
            if fingerprint in current:
                continue
            notice = _resolve(entry, as_of=as_of, context_line=context_line, deliver=deliver, failures=failures)
            if notice is not None:
                sent.append(notice)
    return AlertBatch(sent=sent, delivery_failures=failures)


def resolve_if_open(
    ledger: Ledger,
    *,
    fingerprint: str,
    as_of: date,
    context_line: str,
    deliver: Callable[[Notice], bool],
) -> AlertBatch:
    entry = ledger.entries.get(fingerprint)
    failures: list[str] = []
    if entry is None or entry.resolved_on is not None:
        return AlertBatch(sent=[], delivery_failures=[])
    notice = _resolve(entry, as_of=as_of, context_line=context_line, deliver=deliver, failures=failures)
    return AlertBatch(sent=[notice] if notice else [], delivery_failures=failures)


def context_line(snapshot: Snapshot, decision: GateDecision) -> str:
    return (
        f"{snapshot.program.name} · {snapshot.program.product} · "
        f"check {format_date(snapshot.program.as_of)} · "
        f"{days_phrase(snapshot.days_to_go_live)} · "
        f"gate {decision.recommendation.value} · "
        f"readiness {decision.readiness_score}"
    )


def truncate_jsonl(urls: list[str]) -> None:
    """Clear demo files so a scenario replay is one story, not an append of two."""
    for url in urls:
        path = _jsonl_path(url)
        if path is not None and path.exists():
            path.write_text("", encoding="utf-8")


def _jsonl_path(url: str) -> Path | None:
    parsed = urlparse(url)
    if parsed.scheme != "jsonl":
        return None
    query = parsed.query
    for part in query.split("&"):
        if part.startswith("file="):
            return Path(unquote(part.removeprefix("file=")))
    return None


def _sync_one(
    finding: Finding,
    *,
    ledger: Ledger,
    as_of: date,
    escalation_after_days: int,
    context_line: str,
    deliver: Callable[[Notice], bool],
    failures: list[str],
) -> Notice | None:
    previous = ledger.entries.get(finding.fingerprint)
    if previous is not None and previous.resolved_on is not None:
        previous = None
    action = _classify(previous, finding, as_of, escalation_after_days)
    previous_severity = previous.last_severity if previous is not None else finding.severity.value
    if previous is None:
        entry = LedgerEntry(
            fingerprint=finding.fingerprint,
            rule_id=finding.rule_id,
            entity_id=finding.entity_id,
            title=finding.title,
            first_seen=as_of,
            last_seen=as_of,
            last_severity=finding.severity.value,
        )
    else:
        entry = previous
        entry.last_seen = as_of
    ledger.entries[finding.fingerprint] = entry
    if action is None:
        entry.last_severity = finding.severity.value
        entry.title = finding.title
        return None
    notice = _notice_for(action, finding, entry, as_of, context_line, previous_severity)
    if not deliver(notice):
        failures.append(finding.fingerprint)
        return None
    entry.title = finding.title
    entry.last_severity = finding.severity.value
    entry.alerted = True
    entry.last_alerted = as_of
    if action == "escalation":
        entry.escalated = True
    return notice


def _classify(
    previous: LedgerEntry | None,
    finding: Finding,
    as_of: date,
    escalation_after_days: int,
) -> str | None:
    if SEVERITY_RANK[finding.severity] < ALERT_MIN_RANK:
        return None
    if previous is None or not previous.alerted:
        return "new"
    previous_rank = SEVERITY_RANK[Severity(previous.last_severity)]
    if SEVERITY_RANK[finding.severity] > previous_rank:
        return "upgrade"
    age = (as_of - previous.first_seen).days
    if age >= escalation_after_days and not previous.escalated:
        return "escalation"
    return None


def _notice_for(
    action: str,
    finding: Finding,
    entry: LedgerEntry,
    as_of: date,
    context_line: str,
    previous_severity: str,
) -> Notice:
    if action == "new":
        title = f"Risk — {finding.title}"
        lead = finding.explanation
    elif action == "upgrade":
        title = f"Raised — {finding.title}"
        lead = (
            f"This moved from {previous_severity} to {finding.severity.value}. "
            f"It has been open since {format_date(entry.first_seen)}.\n\n{finding.explanation}"
        )
    else:
        age = (as_of - entry.first_seen).days
        title = f"Still open — {finding.title}"
        lead = (
            f"Still open {age} days, since {format_date(entry.first_seen)}. "
            f"An alert already went out. This is the escalation.\n\n{finding.explanation}"
        )
    body = f"{lead}\n\nNext step: {finding.next_step}\n\n{context_line}"
    return Notice(
        kind=action,
        fingerprint=finding.fingerprint,
        title=title,
        body=body,
        severity=finding.severity.value,
    )


def _resolve(
    entry: LedgerEntry,
    *,
    as_of: date,
    context_line: str,
    deliver: Callable[[Notice], bool],
    failures: list[str],
) -> Notice | None:
    if not entry.alerted:
        entry.resolved_on = as_of
        return None
    notice = Notice(
        kind="resolution",
        fingerprint=entry.fingerprint,
        title=f"Cleared — {entry.title}",
        body=(
            f"No longer an open risk as of {format_date(as_of)}. "
            f"It was {entry.last_severity} when it last alerted.\n\n{context_line}"
        ),
        severity=entry.last_severity,
    )
    if not deliver(notice):
        failures.append(entry.fingerprint)
        return None
    entry.resolved_on = as_of
    return notice


def _notify_type(notice: Notice) -> str:
    if notice.kind == "resolution":
        return NotifyType.SUCCESS
    if notice.severity == Severity.BLOCKING.value:
        return NotifyType.FAILURE
    if notice.severity == Severity.HIGH.value:
        return NotifyType.WARNING
    return NotifyType.INFO
