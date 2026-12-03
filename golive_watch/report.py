"""Plain-text report for a terminal, a README, or a go/no-go meeting."""

from __future__ import annotations

from golive_watch.models import Finding, GateDecision, Severity
from golive_watch.run import CheckResult
from golive_watch.text import checkpoint_label, count_phrase, format_date


def format_report(result: CheckResult) -> str:
    snapshot = result.snapshot
    decision = result.decision
    program = snapshot.program
    lines = [
        f"{program.name} — {program.product}",
        f"Check date: {format_date(program.as_of)} ({checkpoint_label(snapshot.days_to_go_live)})",
        f"Go-live: {format_date(program.go_live)}",
        f"Sites: {', '.join(program.sites)}",
        "",
        f"Readiness: {decision.readiness_score}",
        f"Progress: {decision.progress_score}",
        _penalty_line(decision),
        f"Call: {decision.recommendation.value.upper()}",
        "",
        decision.summary,
        "",
    ]
    grouped = _grouped(result.findings)
    if not result.findings:
        lines.append("Open risks: none.")
    for severity in (Severity.BLOCKING, Severity.HIGH, Severity.WATCH):
        items = grouped[severity]
        if not items:
            continue
        lines.append(severity.value.upper())
        for finding in items:
            lines.append(f"- {finding.title}")
            # A snapshot-level finding (such as a stale snapshot) has no workstream.
            workstream = next((item for item in snapshot.workstreams if item.id == finding.workstream_id), None)
            if workstream is not None:
                lines.append(f"  Workstream: {workstream.name} ({workstream.owner})")
            lines.append(f"  Why: {finding.explanation}")
            lines.append(f"  Next: {finding.next_step}")
        lines.append("")
    counts = ", ".join(
        count_phrase(len(grouped[severity]), severity.value)
        for severity in (Severity.BLOCKING, Severity.HIGH, Severity.WATCH)
        if grouped[severity]
    )
    lines.append(f"Open risks: {counts or 'none'}.")
    if result.notices:
        lines.append("")
        lines.append(f"Alerts sent: {len(result.notices)}")
        for notice in result.notices:
            lines.append(f"  {notice.title}")
    else:
        lines.append("Alerts sent: 0")
    if result.delivery_failures:
        lines.append(f"Delivery failures: {', '.join(result.delivery_failures)}")
    if not result.heartbeat_written:
        lines.append("Heartbeat not refreshed: every alert send failed.")
    return "\n".join(lines).rstrip() + "\n"


def format_brief(results: list[CheckResult]) -> str:
    if not results:
        return "No snapshots.\n"
    program = results[0].snapshot.program
    lines = [
        f"{program.name} — {program.product}",
        f"Go-live {format_date(program.go_live)}",
        "",
    ]
    for result in results:
        snapshot = result.snapshot
        decision = result.decision
        kinds = _kind_counts(result)
        kind_note = ", ".join(f"{count} {name}" for name, count in kinds) or "quiet"
        lines.append(
            f"{checkpoint_label(snapshot.days_to_go_live):<5} "
            f"{format_date(snapshot.program.as_of):<12} "
            f"readiness {decision.readiness_score:<3} "
            f"{decision.recommendation.value:<12} "
            f"{kind_note}"
        )
    lines.append("")
    return "\n".join(lines) + "\n"


def _penalty_line(decision: GateDecision) -> str:
    if decision.raw_penalty == decision.penalty:
        return f"Risk penalty: {decision.penalty}"
    return (
        f"Risk penalty: {decision.penalty} "
        f"(raw {decision.raw_penalty}, capped so the score still shows the work that is done)"
    )


def _grouped(findings: tuple[Finding, ...]) -> dict[Severity, list[Finding]]:
    grouped: dict[Severity, list[Finding]] = {severity: [] for severity in Severity}
    for finding in findings:
        grouped[finding.severity].append(finding)
    return grouped


def _kind_counts(result: CheckResult) -> list[tuple[str, int]]:
    labels = (
        ("new", "new"),
        ("upgrade", "raised"),
        ("escalation", "escalation"),
        ("resolution", "cleared"),
    )
    counts = []
    for kind, label in labels:
        count = sum(1 for notice in result.notices if notice.kind == kind)
        if count:
            counts.append((label, count))
    return counts
