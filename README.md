# Go-live risk monitor

[![Tests](https://github.com/SeeNeilWork/go-live-risk-monitor/actions/workflows/test.yml/badge.svg)](https://github.com/SeeNeilWork/go-live-risk-monitor/actions/workflows/test.yml)

A daily check for a healthcare software go-live. It reads a readiness snapshot, runs a short list of rules, and stays quiet when nothing new is wrong. When something crosses a line, it sends one alert with the reason and a next step. Before the go/no-go meeting it says go, go with conditions, or hold the date.

The sample program is fictional. Sableford Medical Group is three primary care sites moving practice management and the EHR to Fieldnote. Every clinic, payer, product, and person in this repo is made up. There is no patient information.

## Why an implementation team would run it

The last month before go-live fills up with status meetings. Most of the update still says "on track." The items that actually move a date are fewer:

- staff are not trained
- a critical interface failed, was never tested, or is still in testing close to go-live
- a critical-path item is waiting on work that is already late
- a top payer has no enrollment approval
- a high-severity defect has been open too long

Those are the rules. Everything else can stay in the project plan. This does not replace the plan. Someone still keeps the snapshot current, in YAML or in a CSV export from the sheet they already use. The check answers one question: does anyone need to do something today that they were not already told about?

## What the three checkpoints show

Go-live is Monday 15 June 2026. `golive-watch scenario` replays the saved files in order:

```
T-30  16 May 2026  readiness 53  conditional  3 new
T-14  1 Jun 2026   readiness 49  hold         4 new, 2 raised, 1 escalation
T-3   12 Jun 2026  readiness 95  go           7 cleared
```

At T-30 the call is conditional. Training is behind, and the rule stays quiet because it only applies inside the final 14 days. The 835 has failed, eligibility has failed, and a high defect is two days old. None of those hold the date yet. The 837 has not been tested. That is a watch, and watches are not sent.

At T-14 the reported progress is higher (74, up from 63) and the call is worse. Training stalled at 71 percent, with 35 of 120 staff still short. The 835 is now inside the blocking window. The defect is 18 days old. Northwind Health Plan and Riverbend Community Plan are still not approved. Data conversion missed 28 May, and cutover is waiting on it. Eligibility is the same failure as T-30, so that message is an escalation, not a new page. Cedar Mutual was approved before the lead time ran out and never alerted anyone.

At T-3 the blocking items are closed. Readiness is 95. Two watches remain: appointment reminders were never tested, and Lakeshore Advantage, a small payer, is still submitted. The call is go. The channel gets seven cleared notes and nothing new.

A higher progress number does not outvote a blocking rule. At T-14 more of the work is done than at T-30, and the date is on hold anyway.

## Quickstart

Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

golive-watch scenario
golive-watch report data/scenario/t14.yaml
golive-watch watchdog --heartbeat var/scenario/heartbeat.json --ledger var/scenario/ledger.json
streamlit run golive_watch/dashboard.py
pytest
```

`scenario`, `report`, `check`, and `watchdog` run in this process. They do not start Prefect.

`golive-watch flow data/scenario/t30.yaml --ledger var/flow-ledger.json` runs the same check as a Prefect flow. Prefect starts a temporary local server for that run. It does not need Prefect Cloud. The first run takes a few seconds while that server comes up. The separate ledger keeps the flow demo from reusing the scenario's history.

`golive-watch serve data/scenario/t30.yaml` stays running. It schedules the daily check at 06:00 and the watchdog every hour, on this machine. Stop it with Ctrl-C. For a real program, point it at the snapshot file the team updates, not at these demo files.

Exit codes:

- `0` — the command ran
- `2` — `report --strict`, `check --strict`, or `flow --strict` saw a hold, or `watchdog` found the monitor down
- `1` — bad input, or an alert that could not be delivered (`check`, `flow`, and `watchdog`)

When an alert cannot be delivered:

- `check` prints the report with the failed items and exits 1.
- The Prefect flow (`flow`, and the daily run under `serve`) raises an error, so Prefect marks the run failed and the failure hook sends the monitor alert. If the channel is down, that send can fail too. The hook logs it. `flow` prints the error and exits 1.
- If every send in the run failed, the heartbeat is not refreshed, so the watchdog reports the monitor as down once the old heartbeat ages past the limit. A run with nothing to send, or where some sends got through, writes the heartbeat as before.
- Failed items stay unsent in the ledger and are retried on the next run.

## Rules

| Rule | What it looks at | When it holds the date |
| --- | --- | --- |
| Training completion | The workstream with id `training` | Completion is under 90% inside the final 14 days |
| Interface readiness | Each interface | A critical interface that is failed, untested, or still in progress inside 14 days. Before that window, a failed critical interface is high, an untested one is a watch, and one still in progress is not listed. A failed non-critical interface is high, not a hold. An untested non-critical interface is a watch inside 7 days. A non-critical interface still in progress is not listed. |
| Overdue dependency | A workstream that is not finished, whose dependency is past due and not finished | The waiting workstream is on the critical path |
| Payer enrollment | Each payer row | A top payer is unapproved inside 14 days, or a top payer is denied. Between 21 and 14 days, a missing top-payer approval is high. |
| High-severity defects | Open defects marked high | Open 7 days or longer. Younger than that, it is high, not a hold. Low and medium defects are listed and never alert. |
| Stale snapshot | The snapshot's `as_of` date against today's date (UTC) | The snapshot is more than `snapshot_max_age_days` (default 3) older than today. Only `check`, `flow`, and `serve` apply this rule, because only they compare against the clock. |

For a critical interface, "in progress" is not a pass. Inside the blocking window (`interface_blocking_within_days`, 14 in the demo) it holds the date the same way an untested one does, so a critical interface still in testing at T-1 is a hold, not a go.

The numbers live under `policy` in the snapshot. Another program can change them without changing code. `snapshot_max_age_days` is the one optional policy value. Leave it out and the limit is 3 days. If you set it, it must be a whole number, 0 or more.

Every other rule reads the snapshot's own `as_of` date. If nobody edits the file, a daily check would keep reusing the same day and stay quiet. The stale-snapshot rule catches that. It is a blocking finding, so the call is hold until the snapshot is updated. It goes through the normal alert path: one alert, one escalation after `escalation_after_days` counted in real days, and one cleared note once a fresh snapshot comes in. Exactly at the limit is still fresh. With the default, a snapshot dated Monday is fine through Thursday and stale on Friday.

`scenario` replays each checkpoint as if today were that checkpoint's `as_of` date, so the replay never reports a stale snapshot. `check` and `flow` on the demo files compare against today's real date. The demo files are dated May and June 2026, so after that a `check` or `flow` on them reports the snapshot as stale and holds. That is the rule doing its job. A workstream marked `complete` is treated as done by the training rule even if the percent lags. Set the percent to 100 when you close the workstream, because the score uses the percent.

## The gate

Progress is the weighted completion the owners reported. Weights have to name each workstream once and sum to 100. The demo uses training 20, interfaces 25, conversion 20, enrollment 15, hardware 10, cutover 10.

Readiness is that progress minus a penalty: 6 per blocking finding, 3 per high finding, 1 per watch. The penalty caps at 25. At T-14 the raw penalty is 40 and the score uses 25, so the number still shows the work that got done.

The call is separate from the score:

- any blocking finding: hold the date
- no blocking finding, and at least one high finding: go, with conditions
- otherwise: go, and the summary names anything still being watched

## Alerts

Delivery goes through [Apprise](https://github.com/caronc/apprise). One URL is one channel. The demo URL appends a JSON line to a file and can also print it:

```text
jsonl://local?file=/absolute/path/alerts.jsonl&print=yes
```

Pass any other Apprise URL with `--alert-url` (repeat the flag for more than one). Slack, email, and the rest of Apprise's list work the same way. If a send fails, that item is retried on the next run, so a URL that fails partway can duplicate a message on a URL that succeeded. One URL per check is the simple setup. Apprise can also fan out from a single config URL.

A message goes out only when:

- a high or blocking finding is new
- the severity of an open finding went up
- an alerted finding is still open after `escalation_after_days` (14 in the demo) — one escalation, not a daily repeat
- an alerted finding disappears — one cleared note

A watch is stored and not sent. If it later becomes high, that is a new alert. The same finding tomorrow produces nothing. There is no "all clear" message on a quiet day.

The first run alerts on everything already in breach. That is the baseline. Runs after that are quiet unless the picture changes. `scenario` resets its ledger first, so the replay is the same story every time. `check` keeps `var/alert-ledger.json` and only tells you what changed.

Eligibility in the demo is the escalation. It failed at T-30, it was still failing at T-14, and the severity had not changed:

```text
Still open — Eligibility

Still open 16 days, since 16 May 2026. An alert already went out. This is the escalation.

Eligibility (X12 270) failed. The last test was 11 May 2026. Note from the team:
The response did not match the member id format. Front desk can use the payer portal
meanwhile. The project did not mark it critical, so it does not hold the date by itself.

Next step: Jordan Hale should rerun the X12 270 test, attach the result to the
snapshot, and leave the status as failed until that result is a pass.

Sableford Medical Group · Fieldnote · check 1 Jun 2026 · 14 days before go-live · gate hold · readiness 49
```

## If the monitor itself goes quiet

Each successful check writes a heartbeat file. A check where every alert send failed does not count as successful. Two paths notice when the heartbeat stops.

The next daily check looks at the previous heartbeat. Older than 26 hours, it sends one alert, then clears it when this run finishes. The gap is in the log. It does not page on a timer. A missing file on the first run is not an alert.

`golive-watch watchdog` does the same check for the case where the daily job never started. A missing heartbeat is a failure there. The Prefect flow also has a failure hook, so an exception during the check, including alerts that could not be delivered, sends the same monitor alert. The hook and the watchdog share a ledger entry, so a crash and a check on the same day do not both page. If the monitor is still down the next day, that alert escalates once.

## Dashboard

```bash
streamlit run golive_watch/dashboard.py
```

The page only reads the snapshots. Opening it does not send alerts. It starts on the checkpoint with the most blocking items. In the demo that is T-14.

T-30, go with conditions. Readiness 53, nothing blocking yet.

![T-30 checkpoint, go with conditions](docs/screenshots/t30-conditional.png)

T-14, hold the date. Progress moved up to 74. Six blocking items are open.

![T-14 checkpoint, hold the go-live date](docs/screenshots/t14-hold.png)

T-3, go. The blocking items are closed. Two watches remain, and they do not page anyone.

![T-3 checkpoint, go](docs/screenshots/t03-go.png)

## Architecture

```mermaid
flowchart LR
  snap["YAML or CSV snapshot"] --> load["Loader"]
  load --> rules["Rule checks"]
  rules --> gate["Go / no-go gate"]
  rules --> alerts["Alert policy"]
  alerts --> ledger["Ledger"]
  ledger --> apprise["Apprise"]
  apprise --> channel["File, console, or any Apprise URL"]
  gate --> dash["Streamlit dashboard"]
  load --> flow["Prefect daily check"]
  flow --> rules
  flow --> heart["Heartbeat file"]
  watch["Prefect watchdog"] --> heart
  watch --> apprise
```

The check date is the `as_of` field inside the snapshot, not the wall clock. Replaying May and June stays stable. Two things use the clock of the machine that ran the check: the heartbeat, which is what the watchdog compares, and the stale-snapshot rule, which compares `as_of` to today's UTC date.

## Files

YAML is the readable form. `data/scenario/t30.yaml`, `t14.yaml`, and `t03.yaml` are the three checkpoints. `diff -u data/scenario/t30.yaml data/scenario/t14.yaml` is the middle of the story.

CSV is the same model as five files in one directory: `program.csv`, `workstreams.csv`, `interfaces.csv`, `enrollments.csv`, `defects.csv`. `data/examples/t30/` is the T-30 checkpoint in that shape.

```bash
golive-watch export-csv data/scenario/t30.yaml data/examples/t30
```

Dates are ISO (`2026-06-15`). In the CSV files, a list such as sites or dependencies is joined with `|`.

## Tests

```bash
pytest
```

The suite covers each rule, including the day it starts and the day it does not, the gate, dedupe, a single escalation, a failed send that is retried, a cleared item that comes back, the three-checkpoint story, the heartbeat, and one real local Prefect run. CI on GitHub Actions runs Ruff and pytest on Python 3.12 and requires 90% coverage. The rules module is fully covered. `golive_watch/dashboard.py` is the drawing layer and is left out of that number. The figures on the page are built in `golive_watch/view.py`, and those are tested.

## Layout

```text
golive_watch/          rules, gate, alerts, Prefect flows, dashboard
data/scenario/         T-30, T-14, T-3
data/examples/t30/     the same T-30 checkpoint as CSV
docs/screenshots/      the three dashboard views
tests/
.github/workflows/test.yml
```

## Credits

- [Prefect](https://github.com/PrefectHQ/prefect) runs the daily check and the watchdog. A local run does not need Prefect Cloud.
- [Apprise](https://github.com/caronc/apprise) delivers each alert. The channel is whatever URL you give it.
- [Streamlit](https://github.com/streamlit/streamlit) draws the dashboard.

Written by Neil Criscuolo.

This is not a clinical system. It is not connected to a practice, a payer, or a clearinghouse. Do not put real patients, real contracts, or real staff in a snapshot and commit it.
