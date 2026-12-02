import pytest

from golive_watch.gate import evaluate_gate
from golive_watch.models import InterfaceStatus, Recommendation, Severity, WorkstreamStatus
from golive_watch.rules import run_rules
from tests.factories import (
    make_interface,
    make_policy,
    make_snapshot,
    on,
    replace_workstream,
    with_interface,
    workstream,
)


def test_finished_work_is_a_go_at_100():
    decision = evaluate_gate(make_snapshot(), [])
    assert decision.recommendation == Recommendation.GO
    assert decision.progress_score == 100
    assert decision.readiness_score == 100
    assert decision.penalty == 0
    assert decision.reasons == ()
    assert decision.summary.startswith("Go. No open risks.")


def test_a_watch_does_not_change_the_call():
    snapshot = with_interface(
        make_snapshot(as_of=on(3)),
        make_interface(id="sms", name="Appointment reminders (SMS)", kind="SMS", critical=False, status=InterfaceStatus.UNTESTED),
    )
    findings = run_rules(snapshot)
    decision = evaluate_gate(snapshot, findings)
    assert findings[0].severity == Severity.WATCH
    assert decision.recommendation == Recommendation.GO
    assert decision.penalty == 1
    assert decision.readiness_score == 99
    assert "Still watching" in decision.summary


def test_high_is_conditional_and_blocking_is_a_hold_even_when_progress_is_high():
    high = with_interface(
        make_snapshot(as_of=on(30)),
        make_interface(status=InterfaceStatus.FAILED),
    )
    high_decision = evaluate_gate(high, run_rules(high))
    assert high_decision.recommendation == Recommendation.CONDITIONAL
    assert high_decision.reasons == ("Remittance (835)",)

    held = replace_workstream(
        make_snapshot(as_of=on(3)),
        "training",
        status=WorkstreamStatus.IN_PROGRESS,
        completion_pct=100,
    )
    # Completion is met, so force a blocker another way: failed critical interface.
    held = with_interface(held, make_interface(status=InterfaceStatus.FAILED))
    # Keep every workstream at 100 so progress stays high.
    decision = evaluate_gate(held, run_rules(held))
    assert decision.progress_score == 100
    assert decision.recommendation == Recommendation.HOLD
    assert "Hold the 15 Jun 2026" in decision.summary
    assert decision.readiness_score == 94


def test_penalty_is_capped_and_the_score_cannot_go_below_zero():
    snapshot = make_snapshot(as_of=on(1))
    findings = []
    for index in range(10):
        snapshot = with_interface(
            snapshot,
            make_interface(
                id=f"fail-{index}",
                name=f"Feed {index}",
                status=InterfaceStatus.FAILED,
                critical=True,
            ),
        )
    findings = run_rules(snapshot)
    decision = evaluate_gate(snapshot, findings)
    assert decision.raw_penalty == 60
    assert decision.penalty == 25
    assert decision.readiness_score == 75

    early = make_snapshot(
        as_of=on(40),
        workstreams=tuple(
            workstream(item, completion_pct=0, status=WorkstreamStatus.NOT_STARTED) for item in (
                "training",
                "interfaces",
                "conversion",
                "enrollment",
                "hardware",
                "cutover",
            )
        ),
        policy=make_policy(score_penalty_cap=100, score_penalty_watch=50),
    )
    watched = with_interface(
        early,
        make_interface(status=InterfaceStatus.UNTESTED, critical=True),
    )
    floor = evaluate_gate(watched, run_rules(watched))
    assert floor.progress_score == 0
    assert floor.readiness_score == 0


def test_weights_have_to_match_the_workstreams():
    snapshot = make_snapshot(policy=make_policy(weights={"training": 100}))
    with pytest.raises(ValueError):
        evaluate_gate(snapshot, [])
