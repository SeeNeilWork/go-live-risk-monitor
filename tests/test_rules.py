from datetime import date, timedelta

from golive_watch.models import (
    DefectSeverity,
    DefectStatus,
    EnrollmentStatus,
    InterfaceStatus,
    Severity,
    WorkstreamStatus,
)
from golive_watch.rules import run_rules
from tests.factories import (
    GO_LIVE,
    make_defect,
    make_enrollment,
    make_interface,
    make_snapshot,
    on,
    replace_workstream,
    with_enrollment,
    with_interface,
)


def fingerprints(snapshot):
    return [(item.fingerprint, item.severity) for item in run_rules(snapshot)]


def test_clean_snapshot_is_quiet():
    assert run_rules(make_snapshot()) == []


def test_training_is_quiet_outside_the_window_and_when_the_plan_is_met():
    early = replace_workstream(
        make_snapshot(as_of=on(30)),
        "training",
        status=WorkstreamStatus.IN_PROGRESS,
        completion_pct=40,
    )
    assert fingerprints(early) == []

    met = replace_workstream(
        make_snapshot(as_of=on(14)),
        "training",
        status=WorkstreamStatus.IN_PROGRESS,
        completion_pct=90,
    )
    assert fingerprints(met) == []

    done = replace_workstream(
        make_snapshot(as_of=on(3)),
        "training",
        status=WorkstreamStatus.COMPLETE,
        completion_pct=50,
    )
    assert fingerprints(done) == []


def test_training_blocks_inside_the_window_and_names_the_headcount():
    snapshot = replace_workstream(
        make_snapshot(as_of=on(14)),
        "training",
        status=WorkstreamStatus.IN_PROGRESS,
        completion_pct=71,
        staff_required=120,
        staff_complete=85,
        owner="Maya Chen",
    )
    finding = run_rules(snapshot)[0]
    assert finding.severity == Severity.BLOCKING
    assert finding.fingerprint == "training_completion:training"
    assert "71%" in finding.explanation
    assert "85 of 120" in finding.explanation
    assert "Maya Chen" in finding.next_step
    assert "Fieldnote" in finding.explanation


def test_training_rule_ignores_a_program_with_no_training_workstream():
    snapshot = make_snapshot()
    snapshot = replace_workstream(snapshot, "training", id="enablement", name="Enablement")
    # The weight map still says training, so the gate would reject this.
    # The rule itself should not invent a finding.
    from golive_watch.rules import training_completion

    assert training_completion(snapshot) == []


def test_interface_severity_depends_on_critical_and_how_close_go_live_is():
    cases = [
        (InterfaceStatus.FAILED, True, 30, Severity.HIGH),
        (InterfaceStatus.FAILED, True, 15, Severity.HIGH),
        (InterfaceStatus.FAILED, True, 14, Severity.BLOCKING),
        (InterfaceStatus.FAILED, False, 40, Severity.HIGH),
        (InterfaceStatus.UNTESTED, True, 15, Severity.WATCH),
        (InterfaceStatus.UNTESTED, True, 14, Severity.BLOCKING),
        (InterfaceStatus.UNTESTED, False, 8, None),
        (InterfaceStatus.UNTESTED, False, 7, Severity.WATCH),
        # A critical interface still in testing holds the date inside the blocking
        # window, the same as an untested one. Outside the window it is not listed.
        (InterfaceStatus.IN_PROGRESS, True, 15, None),
        (InterfaceStatus.IN_PROGRESS, True, 14, Severity.BLOCKING),
        (InterfaceStatus.IN_PROGRESS, True, 1, Severity.BLOCKING),
        (InterfaceStatus.IN_PROGRESS, True, 0, Severity.BLOCKING),
        # Non-critical in-progress interfaces never hold the date and are not listed.
        (InterfaceStatus.IN_PROGRESS, False, 15, None),
        (InterfaceStatus.IN_PROGRESS, False, 14, None),
        (InterfaceStatus.IN_PROGRESS, False, 1, None),
        (InterfaceStatus.PASSED, True, 1, None),
    ]
    for status, critical, days, expected in cases:
        snapshot = with_interface(
            make_snapshot(as_of=on(days)),
            make_interface(status=status, critical=critical, last_tested=None, notes="Payer ID mismatch"),
        )
        found = [item for item in run_rules(snapshot) if item.rule_id == "interface_readiness"]
        if expected is None:
            assert found == [], (status, critical, days)
        else:
            assert len(found) == 1
            assert found[0].severity == expected
            if status == InterfaceStatus.FAILED:
                assert "Payer ID mismatch" in found[0].explanation
                assert "no test date" in found[0].explanation
                assert "leave the status as failed" in found[0].next_step
            if status == InterfaceStatus.UNTESTED and expected is not None:
                assert "Untested is not a pass" in found[0].next_step
            if status == InterfaceStatus.IN_PROGRESS:
                assert "still in testing" in found[0].explanation
                assert "In progress is not a pass" in found[0].next_step


def test_critical_in_progress_interface_follows_the_policy_window():
    from golive_watch.gate import evaluate_gate
    from tests.factories import make_policy

    policy = make_policy(interface_blocking_within_days=10)
    item = make_interface(status=InterfaceStatus.IN_PROGRESS, critical=True)
    outside = with_interface(make_snapshot(as_of=on(11), policy=policy), item)
    inside = with_interface(make_snapshot(as_of=on(10), policy=policy), item)
    assert fingerprints(outside) == []
    assert fingerprints(inside) == [("interface_readiness:era-835", Severity.BLOCKING)]
    # A blocking interface finding means the gate holds the date, even at T-1.
    late = with_interface(make_snapshot(as_of=on(1)), item)
    assert evaluate_gate(late, run_rules(late)).recommendation.value == "hold"


def test_interface_without_a_known_kind_still_explains_the_gap():
    snapshot = with_interface(
        make_snapshot(as_of=on(10)),
        make_interface(id="fax", name="Referral fax", kind="fax", status=InterfaceStatus.FAILED),
    )
    finding = run_rules(snapshot)[0]
    assert "fax" in finding.explanation


def test_overdue_dependency_blocks_only_an_open_critical_path_item():
    base = make_snapshot(as_of=date(2026, 6, 1))
    quiet = replace_workstream(
        base,
        "cutover",
        status=WorkstreamStatus.IN_PROGRESS,
        dependencies=("conversion",),
    )
    quiet = replace_workstream(quiet, "conversion", due=date(2026, 6, 1), status=WorkstreamStatus.IN_PROGRESS)
    assert run_rules(quiet) == []

    overdue = replace_workstream(
        quiet, "conversion", due=date(2026, 5, 31), status=WorkstreamStatus.IN_PROGRESS, owner="Priya Shah"
    )
    finding = run_rules(overdue)[0]
    assert finding.severity == Severity.BLOCKING
    assert finding.entity_id == "cutover:conversion"
    assert "Priya Shah" in finding.explanation

    finished_dependency = replace_workstream(overdue, "conversion", status=WorkstreamStatus.COMPLETE)
    assert run_rules(finished_dependency) == []

    finished_cutover = replace_workstream(overdue, "cutover", status=WorkstreamStatus.COMPLETE)
    assert run_rules(finished_cutover) == []

    not_critical = replace_workstream(overdue, "cutover", critical_path=False)
    assert run_rules(not_critical)[0].severity == Severity.HIGH


def test_payer_enrollment_windows():
    def one(status, top, days):
        snapshot = with_enrollment(
            make_snapshot(as_of=on(days)),
            make_enrollment(status=status, top_payer=top),
        )
        return [item for item in run_rules(snapshot) if item.rule_id == "payer_enrollment"]

    assert one(EnrollmentStatus.APPROVED, True, 1) == []
    assert one(EnrollmentStatus.SUBMITTED, True, 22) == []
    assert one(EnrollmentStatus.SUBMITTED, True, 21)[0].severity == Severity.HIGH
    assert one(EnrollmentStatus.NOT_STARTED, True, 15)[0].severity == Severity.HIGH
    assert one(EnrollmentStatus.SUBMITTED, True, 14)[0].severity == Severity.BLOCKING
    assert one(EnrollmentStatus.DENIED, True, 40)[0].severity == Severity.BLOCKING
    assert one(EnrollmentStatus.DENIED, False, 40)[0].severity == Severity.HIGH
    assert one(EnrollmentStatus.SUBMITTED, False, 14)[0].severity == Severity.WATCH
    assert one(EnrollmentStatus.SUBMITTED, False, 15) == []
    blocking = one(EnrollmentStatus.SUBMITTED, True, 3)[0]
    assert "34%" in blocking.explanation
    assert "Northwind Health Plan" in blocking.title


def test_only_an_open_high_defect_counts_and_age_raises_it():
    as_of = date(2026, 6, 1)

    def with_defect(**changes):
        return make_snapshot(as_of=as_of, defects=(make_defect(opened=as_of - timedelta(days=7), **changes),))

    assert run_rules(with_defect(severity=DefectSeverity.LOW)) == []
    assert run_rules(with_defect(severity=DefectSeverity.MEDIUM)) == []
    assert run_rules(with_defect(status=DefectStatus.RESOLVED)) == []

    aged = run_rules(with_defect())[0]
    assert aged.severity == Severity.BLOCKING
    assert "7 days" in aged.explanation

    young = make_snapshot(
        as_of=as_of,
        defects=(make_defect(opened=as_of - timedelta(days=6)),),
    )
    assert run_rules(young)[0].severity == Severity.HIGH

    future = make_snapshot(
        as_of=as_of,
        defects=(make_defect(opened=as_of + timedelta(days=2)),),
    )
    assert "open 0 days" in run_rules(future)[0].explanation


def test_findings_are_sorted_blocking_first():
    snapshot = with_interface(
        make_snapshot(as_of=on(3)),
        make_interface(status=InterfaceStatus.UNTESTED, critical=False, id="sms", name="SMS"),
    )
    snapshot = replace_workstream(
        snapshot,
        "training",
        status=WorkstreamStatus.IN_PROGRESS,
        completion_pct=10,
    )
    severities = [item.severity for item in run_rules(snapshot)]
    assert severities[0] == Severity.BLOCKING
    assert severities[-1] == Severity.WATCH


def test_go_live_day_still_fires():
    snapshot = replace_workstream(
        make_snapshot(as_of=GO_LIVE),
        "training",
        status=WorkstreamStatus.IN_PROGRESS,
        completion_pct=10,
    )
    assert "go-live day" in run_rules(snapshot)[0].explanation
