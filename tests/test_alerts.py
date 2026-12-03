import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from golive_watch.alerts import (
    Ledger,
    file_alert_url,
    make_deliver,
    monitor_finding,
    sync_alerts,
)
from golive_watch.errors import SnapshotError
from golive_watch.models import InterfaceStatus
from golive_watch.rules import run_rules
from tests.factories import make_interface, make_snapshot, on, with_interface


def _deliver_to(path: Path):
    return make_deliver([file_alert_url(path)])


def _high(as_of: date):
    return with_interface(
        make_snapshot(as_of=as_of),
        make_interface(status=InterfaceStatus.FAILED, critical=True),
    )


def test_repeat_alerts_are_suppressed_until_the_issue_is_old_enough_to_escalate(tmp_path):
    log = tmp_path / "alerts.jsonl"
    deliver = _deliver_to(log)
    ledger = Ledger()
    # A failed interface that is not critical stays high no matter how close go-live is,
    # so the second check is an escalation rather than a severity change.
    steady = make_interface(
        id="elig-270",
        name="Eligibility (270)",
        kind="X12 270",
        critical=False,
        status=InterfaceStatus.FAILED,
    )

    def at(day):
        return with_interface(make_snapshot(as_of=day), steady)

    first_day = on(30)
    first = sync_alerts(
        run_rules(at(first_day)),
        ledger=ledger,
        as_of=first_day,
        escalation_after_days=14,
        context_line="check one",
        deliver=deliver,
        resolve_missing=True,
    )
    assert [item.kind for item in first.sent] == ["new"]

    again = sync_alerts(
        run_rules(at(first_day)),
        ledger=ledger,
        as_of=first_day,
        escalation_after_days=14,
        context_line="check two",
        deliver=deliver,
        resolve_missing=True,
    )
    assert again.sent == []

    later_day = first_day + timedelta(days=14)
    escalated = sync_alerts(
        run_rules(at(later_day)),
        ledger=ledger,
        as_of=later_day,
        escalation_after_days=14,
        context_line="check three",
        deliver=deliver,
        resolve_missing=True,
    )
    assert [item.kind for item in escalated.sent] == ["escalation"]
    assert "This is the escalation." in escalated.sent[0].body

    third = sync_alerts(
        run_rules(at(later_day + timedelta(days=10))),
        ledger=ledger,
        as_of=later_day + timedelta(days=10),
        escalation_after_days=14,
        context_line="check four",
        deliver=deliver,
        resolve_missing=True,
    )
    assert third.sent == []


def test_a_watch_is_recorded_and_does_not_page_until_it_rises(tmp_path):
    ledger = Ledger()
    log = tmp_path / "golive-watch.jsonl"
    log.write_text("", encoding="utf-8")
    watched = with_interface(
        make_snapshot(as_of=on(20)),
        make_interface(status=InterfaceStatus.UNTESTED, critical=True),
    )
    quiet = sync_alerts(
        run_rules(watched),
        ledger=ledger,
        as_of=watched.program.as_of,
        escalation_after_days=14,
        context_line="watch",
        deliver=_deliver_to(log),
        resolve_missing=True,
    )
    assert quiet.sent == []
    entry = ledger.entries["interface_readiness:era-835"]
    assert entry.alerted is False
    assert entry.last_severity == "watch"

    raised = with_interface(
        make_snapshot(as_of=on(10)),
        make_interface(status=InterfaceStatus.FAILED, critical=True),
    )
    sent = sync_alerts(
        run_rules(raised),
        ledger=ledger,
        as_of=raised.program.as_of,
        escalation_after_days=14,
        context_line="now high",
        deliver=_deliver_to(log),
        resolve_missing=True,
    )
    assert sent.sent[0].kind == "new"


def test_severity_increase_is_an_upgrade_and_names_both_levels(tmp_path):
    ledger = Ledger()
    log = tmp_path / "golive-upgrade.jsonl"
    log.write_text("", encoding="utf-8")
    high = _high(on(20))
    sync_alerts(
        run_rules(high),
        ledger=ledger,
        as_of=high.program.as_of,
        escalation_after_days=14,
        context_line="high",
        deliver=_deliver_to(log),
        resolve_missing=True,
    )
    blocking = _high(on(5))
    sent = sync_alerts(
        run_rules(blocking),
        ledger=ledger,
        as_of=blocking.program.as_of,
        escalation_after_days=14,
        context_line="blocking",
        deliver=_deliver_to(log),
        resolve_missing=True,
    )
    assert sent.sent[0].kind == "upgrade"
    assert "moved from high to blocking" in sent.sent[0].body
    assert ledger.entries["interface_readiness:era-835"].escalated is False


def test_a_failed_send_is_retried_and_a_clear_is_sent_once():
    calls = {"n": 0}

    def flaky(notice):
        calls["n"] += 1
        return calls["n"] > 1

    ledger = Ledger()
    snapshot = _high(on(20))
    failed = sync_alerts(
        run_rules(snapshot),
        ledger=ledger,
        as_of=snapshot.program.as_of,
        escalation_after_days=14,
        context_line="x",
        deliver=flaky,
        resolve_missing=True,
    )
    assert failed.sent == []
    assert failed.delivery_failures == ["interface_readiness:era-835"]
    assert ledger.entries["interface_readiness:era-835"].alerted is False

    retried = sync_alerts(
        run_rules(snapshot),
        ledger=ledger,
        as_of=snapshot.program.as_of,
        escalation_after_days=14,
        context_line="x",
        deliver=flaky,
        resolve_missing=True,
    )
    assert retried.sent[0].kind == "new"

    cleared = sync_alerts(
        [],
        ledger=ledger,
        as_of=snapshot.program.as_of + timedelta(days=1),
        escalation_after_days=14,
        context_line="cleared",
        deliver=flaky,
        resolve_missing=True,
    )
    assert cleared.sent[0].kind == "resolution"
    assert cleared.sent[0].title.startswith("Cleared —")

    again = sync_alerts(
        [],
        ledger=ledger,
        as_of=snapshot.program.as_of + timedelta(days=2),
        escalation_after_days=14,
        context_line="cleared",
        deliver=flaky,
        resolve_missing=True,
    )
    assert again.sent == []


def test_a_cleared_item_that_comes_back_alerts_again():
    ledger = Ledger()
    snapshot = _high(on(20))

    def ok(notice):
        return True

    sync_alerts(run_rules(snapshot), ledger=ledger, as_of=snapshot.program.as_of, escalation_after_days=14, context_line="a", deliver=ok, resolve_missing=True)
    sync_alerts([], ledger=ledger, as_of=on(10), escalation_after_days=14, context_line="b", deliver=ok, resolve_missing=True)
    returned = sync_alerts(run_rules(snapshot), ledger=ledger, as_of=on(5), escalation_after_days=14, context_line="c", deliver=ok, resolve_missing=True)
    assert returned.sent[0].kind == "new"
    assert ledger.entries["interface_readiness:era-835"].resolved_on is None


def test_jsonl_notifier_writes_a_line_and_rejects_a_bad_url(tmp_path):
    log = tmp_path / "nested" / "alerts.jsonl"
    deliver = make_deliver([file_alert_url(log, echo=False)])
    finding = run_rules(_high(on(20)))[0]
    sent = sync_alerts([finding], ledger=Ledger(), as_of=on(20), escalation_after_days=14, context_line="file", deliver=deliver, resolve_missing=False)
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["title"] == sent.sent[0].title
    assert "Remittance" in rows[0]["body"]
    with pytest.raises(SnapshotError):
        make_deliver(["this is not a url"])


def test_a_normal_apprise_url_is_accepted_without_sending():
    deliver = make_deliver(["mailto://user:pass@example.com"])
    assert callable(deliver)


def test_monitor_sync_does_not_clear_open_risks():
    ledger = Ledger()

    def ok(notice):
        return True

    risk = run_rules(_high(on(20)))[0]
    sync_alerts([risk], ledger=ledger, as_of=on(20), escalation_after_days=14, context_line="risk", deliver=ok, resolve_missing=True)
    sync_alerts(
        [monitor_finding("down")],
        ledger=ledger,
        as_of=date(2026, 6, 2),
        escalation_after_days=1,
        context_line="monitor",
        deliver=ok,
        resolve_missing=False,
    )
    assert ledger.entries[risk.fingerprint].resolved_on is None
    assert ledger.entries["monitor:daily-readiness-check"].alerted is True


def test_ledger_round_trip(tmp_path):
    ledger = Ledger()

    def ok(notice):
        return True

    sync_alerts(run_rules(_high(on(20))), ledger=ledger, as_of=on(20), escalation_after_days=14, context_line="s", deliver=ok, resolve_missing=True)
    path = tmp_path / "ledger.json"
    ledger.save(path)
    loaded = Ledger.load(path)
    assert loaded.entries["interface_readiness:era-835"].alerted is True
    assert loaded.entries["interface_readiness:era-835"].first_seen == on(20)
