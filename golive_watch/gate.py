"""Turn workstream progress and open findings into a go / conditional / hold call."""

from __future__ import annotations

from golive_watch.models import Finding, GateDecision, Recommendation, Severity, Snapshot
from golive_watch.text import count_phrase, format_date


def evaluate_gate(snapshot: Snapshot, findings: list[Finding]) -> GateDecision:
    """Score the snapshot and say whether the go-live date can stay.

    Progress is the weighted completion the owners reported. Readiness is that
    number minus a penalty for open findings, and the penalty is capped so a
    stack of blockers cannot push the score to zero and hide the work that is
    done. The call is separate from the score: any blocking finding is a hold.
    """
    _check_weights(snapshot)
    progress = round(
        sum(snapshot.policy.weights[item.id] / 100 * item.completion_pct for item in snapshot.workstreams)
    )
    raw_penalty = 0
    for finding in findings:
        if finding.severity == Severity.BLOCKING:
            raw_penalty += snapshot.policy.score_penalty_blocking
        elif finding.severity == Severity.HIGH:
            raw_penalty += snapshot.policy.score_penalty_high
        else:
            raw_penalty += snapshot.policy.score_penalty_watch
    penalty = min(raw_penalty, snapshot.policy.score_penalty_cap)
    readiness = max(0, min(100, progress - penalty))
    blocking = [item for item in findings if item.severity == Severity.BLOCKING]
    high = [item for item in findings if item.severity == Severity.HIGH]
    watches = [item for item in findings if item.severity == Severity.WATCH]
    when = format_date(snapshot.program.go_live)
    if blocking:
        recommendation = Recommendation.HOLD
        summary = (
            f"Hold the {when} go-live date. {count_phrase(len(blocking), 'blocking item')} "
            f"{'is' if len(blocking) == 1 else 'are'} open. Keep the date only if each one is "
            f"closed with evidence before the go/no-go meeting. Otherwise move the date."
        )
        reasons = tuple(item.title for item in blocking)
    elif high:
        recommendation = Recommendation.CONDITIONAL
        summary = (
            f"Go, with conditions. The {when} date can stay on the calendar. "
            f"{count_phrase(len(high), 'high item')} "
            f"{'needs' if len(high) == 1 else 'need'} an owner and a close date before the next "
            f"checkpoint. None of them hold the date yet."
        )
        reasons = tuple(item.title for item in high)
    else:
        recommendation = Recommendation.GO
        if watches:
            names = "; ".join(item.title for item in watches)
            summary = (
                f"Go. Nothing blocking and nothing high. The {when} date can stay. "
                f"Still watching: {names}."
            )
            reasons = tuple(item.title for item in watches)
        else:
            summary = f"Go. No open risks. The {when} date can stay."
            reasons = ()
    return GateDecision(
        progress_score=progress,
        readiness_score=readiness,
        penalty=penalty,
        raw_penalty=raw_penalty,
        recommendation=recommendation,
        summary=summary,
        reasons=reasons,
    )


def _check_weights(snapshot: Snapshot) -> None:
    ids = {item.id for item in snapshot.workstreams}
    if set(snapshot.policy.weights) != ids:
        raise ValueError("Every workstream needs a weight, and every weight needs a workstream.")
    total = sum(snapshot.policy.weights.values())
    if abs(total - 100) > 0.01:
        raise ValueError(f"Workstream weights must sum to 100, not {total:g}.")
