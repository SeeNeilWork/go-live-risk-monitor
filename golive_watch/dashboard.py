"""Read-only dashboard. It does not send alerts."""

from __future__ import annotations

from html import escape
from pathlib import Path

import streamlit as st

from golive_watch.errors import SnapshotError
from golive_watch.gate import evaluate_gate
from golive_watch.loaders import load_scenario
from golive_watch.rules import run_rules
from golive_watch.text import format_date
from golive_watch.view import ViewModel, build_view

CALL_LABEL = {
    "go": "Go",
    "conditional": "Go, with conditions",
    "hold": "Hold the date",
}


def main() -> None:
    st.set_page_config(
        page_title="Go-live risk monitor",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _css()
    st.sidebar.markdown("**Snapshot**")
    folder = Path(st.sidebar.text_input("Snapshot folder", _default_dir()))
    try:
        snapshots = load_scenario(folder)
    except SnapshotError as exc:
        st.error(str(exc))
        return
    labels = [f"{_checkpoint(item)} · {format_date(item.program.as_of)}" for item in snapshots]
    st.sidebar.markdown("**Checkpoint**")
    st.sidebar.caption(
        "Saved pictures of one fictional rollout. The check date is inside the file, "
        "so this page does not move as the calendar does."
    )
    choice = st.sidebar.radio(
        "Checkpoint",
        labels,
        index=_default_index(snapshots),
        label_visibility="collapsed",
    )
    snapshot = snapshots[labels.index(choice)]
    findings = run_rules(snapshot)
    decision = evaluate_gate(snapshot, findings)
    view = build_view(snapshot, findings, decision)
    _render(view)


def _default_dir() -> str:
    local = Path("data/scenario")
    if local.exists():
        return str(local)
    packaged = Path(__file__).resolve().parents[1] / "data" / "scenario"
    return str(packaged)


def _default_index(snapshots) -> int:
    best = 0
    best_count = -1
    for index, snapshot in enumerate(snapshots):
        count = sum(1 for item in run_rules(snapshot) if item.severity.value == "blocking")
        if count > best_count:
            best = index
            best_count = count
    return best


def _checkpoint(snapshot) -> str:
    days = snapshot.days_to_go_live
    return f"T-{days}" if days >= 0 else f"T+{abs(days)}"


def _render(view: ViewModel) -> None:
    st.markdown(
        f"<p class='eyebrow'>{escape(view.program_name)} · {escape(view.product)}</p>"
        f"<h1>{escape(view.checkpoint)} · {escape(view.as_of)}</h1>",
        unsafe_allow_html=True,
    )
    st.caption(f"Go-live {view.go_live}. {view.summary}")
    one, two, three, four = st.columns(4)
    one.metric("Readiness", view.readiness_score)
    two.metric("Progress", view.progress_score)
    three.metric("Days to go-live", view.days_to_go_live)
    four.metric("Blocking", view.blocking_count)
    penalty = (
        f"Risk penalty {view.penalty}."
        if view.penalty == view.raw_penalty
        else f"Risk penalty {view.penalty} (raw {view.raw_penalty}, then capped)."
    )
    st.caption(
        "Readiness is weighted workstream progress minus that penalty. "
        f"{penalty} A blocking item holds the date even when progress is high. "
        f"Open now: {view.blocking_count} blocking, {view.high_count} high, {view.watch_count} watch."
    )
    st.markdown(
        f"<div class='call call-{escape(view.recommendation)}'>"
        f"<div class='call-label'>{escape(CALL_LABEL[view.recommendation])}</div>"
        f"<p>{escape(view.summary_line)}</p></div>",
        unsafe_allow_html=True,
    )

    left, right = st.columns((1.1, 0.9))
    with left:
        st.subheader("Open risks by workstream")
        if view.risk_counts:
            st.altair_chart(_risk_chart(view), width="stretch")
        else:
            st.markdown("<p class='quiet'>No open risks at this checkpoint.</p>", unsafe_allow_html=True)
    with right:
        st.subheader("Final 30 days")
        st.markdown(_timeline(view), unsafe_allow_html=True)

    st.subheader("What the rules found")
    if not view.findings:
        st.markdown("<p class='quiet'>Nothing. The channel would be quiet too.</p>", unsafe_allow_html=True)
    else:
        st.markdown(_findings(view), unsafe_allow_html=True)

    st.subheader("Workstreams")
    st.markdown(_workstreams(view), unsafe_allow_html=True)

    board, payers = st.columns(2)
    with board:
        st.subheader("Interface tests")
        st.markdown(_board(view.interfaces), unsafe_allow_html=True)
    with payers:
        st.subheader("Payer enrollment")
        st.markdown(_board(view.enrollments), unsafe_allow_html=True)

    st.subheader("Defects")
    st.caption("Low and medium defects stay on this list. Only an open high defect can alert.")
    st.markdown(_board(view.defects), unsafe_allow_html=True)
    st.caption(
        "This page only reads the snapshot. Alerts go out from the daily check, not from the dashboard."
    )


def _risk_chart(view: ViewModel):
    import altair as alt
    import pandas as pd

    order = {"blocking": 0, "high": 1, "watch": 2}
    frame = pd.DataFrame(
        [
            {
                "workstream": item.workstream,
                "severity": item.severity,
                "count": item.count,
                "sort": order.get(item.severity, 9),
            }
            for item in view.risk_counts
        ]
    )
    return (
        alt.Chart(frame)
        .mark_bar()
        .encode(
            y=alt.Y("workstream:N", sort="-x", title=None),
            x=alt.X("count:Q", stack="zero", title="Open risks"),
            color=alt.Color(
                "severity:N",
                title=None,
                scale=alt.Scale(
                    domain=["blocking", "high", "watch"],
                    range=["#8E2F2F", "#C47B2B", "#8A93A0"],
                ),
            ),
            order=alt.Order("sort:Q"),
        )
        .properties(height=260)
    )


def _timeline(view: ViewModel) -> str:
    anchor = view.elapsed_pct
    if anchor < 8:
        shift = "0"
    elif anchor > 92:
        shift = "-100%"
    else:
        shift = "-50%"
    items = "".join(
        f"<li class='ms ms-{escape(item.state)}'><span>{escape(item.when)}</span> {escape(item.label)}</li>"
        for item in view.milestones
    )
    return (
        f"<div class='track' aria-label='Days elapsed in the final 30'>"
        f"<div class='track-fill' style='width:{anchor}%'></div>"
        f"<div class='track-mark' style='left:{anchor}%;transform:translateX({shift})'>{escape(view.checkpoint)}</div>"
        f"</div><ul class='milestones'>{items}</ul>"
    )


def _findings(view: ViewModel) -> str:
    cards = []
    for finding in view.findings:
        name, owner = _workstream_bits(view, finding.workstream_id)
        cards.append(
            "<article class='finding finding-"
            + escape(finding.severity.value)
            + "'>"
            + f"<div class='tag'>{escape(finding.severity.value)}</div>"
            + f"<h3>{escape(finding.title)}</h3>"
            + f"<p class='meta'>{escape(name)}"
            + (f" · {escape(owner)}" if owner else "")
            + "</p>"
            + f"<p>{escape(finding.explanation)}</p>"
            + f"<p class='next'><strong>Next.</strong> {escape(finding.next_step)}</p>"
            + "</article>"
        )
    return "".join(cards)


def _workstream_bits(view: ViewModel, workstream_id: str) -> tuple[str, str]:
    for row in view.workstreams:
        if row.id == workstream_id:
            return row.name, row.owner
    return workstream_id, ""


def _workstreams(view: ViewModel) -> str:
    rows = []
    for item in view.workstreams:
        flag = " <span class='late'>overdue</span>" if item.overdue else ""
        note = f"<div class='note'>{escape(item.note)}</div>" if item.note else ""
        rows.append(
            "<tr>"
            f"<td>{escape(item.name)}{flag}</td>"
            f"<td>{escape(item.owner)}</td>"
            f"<td>{escape(item.status)}</td>"
            f"<td>{escape(item.due)}</td>"
            f"<td><div class='bar'><div style='width:{item.completion_pct:.0f}%'></div></div>"
            f"{item.completion_pct:.0f}%</td>"
            "</tr>"
            + (f"<tr class='note-row'><td colspan='5'>{note}</td></tr>" if note else "")
        )
    return (
        "<table class='grid'><thead><tr><th>Workstream</th><th>Owner</th><th>Status</th>"
        "<th>Due</th><th>Completion</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def _board(rows) -> str:
    if not rows:
        return "<p class='quiet'>None on this snapshot.</p>"
    body = []
    for item in rows:
        extra = f"<div class='note'>{escape(item.extra)}</div>" if item.extra else ""
        body.append(
            "<tr>"
            f"<td>{escape(item.name)}<div class='note'>{escape(item.detail)}</div></td>"
            f"<td class='status status-{escape(item.status)}'>{escape(item.status.replace('_', ' '))}</td>"
            f"<td>{escape(item.owner)}</td>"
            "</tr>"
            + (f"<tr class='note-row'><td colspan='3'>{extra}</td></tr>" if extra else "")
        )
    return (
        "<table class='grid'><thead><tr><th></th><th>Status</th><th>Owner</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table>"
    )


def _css() -> None:
    st.markdown(
        """
        <style>
        header[data-testid="stHeader"], footer, #MainMenu { visibility: hidden; height: 0; }
        .stApp { background: #f4f1ea; }
        h1 { font-family: Georgia, "Iowan Old Style", serif; font-weight: 500; letter-spacing: -0.02em; }
        h2, h3 { font-weight: 600; }
        .eyebrow { text-transform: uppercase; letter-spacing: 0.08em; font-size: 0.78rem;
                   color: #5c564c; margin-bottom: 0; }
        .call { border-radius: 10px; padding: 16px 18px; margin: 8px 0 18px; }
        .call p { margin: 6px 0 0; font-family: Georgia, serif; font-size: 1.12rem; line-height: 1.45; }
        .call-label { font-size: 0.78rem; letter-spacing: 0.08em; text-transform: uppercase; font-weight: 700; }
        .call-go { background: #e5f2ea; color: #1e6b45; }
        .call-conditional { background: #f8f0de; color: #8a5a12; }
        .call-hold { background: #f8e8e6; color: #8e2f2f; }
        .finding { background: white; border-left: 4px solid #c8c2b6; border-radius: 8px;
                   padding: 12px 14px; margin-bottom: 10px; }
        .finding-blocking { border-left-color: #8e2f2f; }
        .finding-high { border-left-color: #c47b2b; }
        .finding-watch { border-left-color: #8a93a0; }
        .finding h3 { margin: 0 0 4px; font-size: 1.02rem; }
        .finding .tag { font-size: 0.72rem; letter-spacing: 0.06em; text-transform: uppercase; color: #5c564c; }
        .finding .meta, .note, .quiet { color: #5c564c; font-size: 0.9rem; }
        .finding .next { margin-bottom: 0; }
        .track { position: relative; height: 10px; background: #e4e0d8; border-radius: 99px; margin: 28px 8px 18px; }
        .track-fill { height: 10px; background: #1f3a5f; border-radius: 99px; }
        .track-mark { position: absolute; top: -22px;
                      font-size: 0.78rem; color: #1f3a5f; font-weight: 700; }
        .milestones { list-style: none; padding: 0; margin: 0; }
        .milestones li { padding: 4px 0; border-bottom: 1px solid #e4e0d8; font-size: 0.92rem; }
        .milestones span { display: inline-block; width: 7.2rem; color: #5c564c; }
        .ms-overdue { color: #8e2f2f; }
        .ms-today { font-weight: 700; }
        table.grid { width: 100%; border-collapse: collapse; background: white; border-radius: 8px; }
        table.grid th, table.grid td { text-align: left; padding: 8px 10px; border-bottom: 1px solid #eeeae3;
                                       vertical-align: top; font-size: 0.92rem; }
        table.grid th { color: #5c564c; font-weight: 600; font-size: 0.75rem; letter-spacing: 0.04em;
                        text-transform: uppercase; }
        .bar { background: #e4e0d8; height: 6px; border-radius: 99px; width: 88px; display: inline-block;
               margin-right: 6px; vertical-align: middle; }
        .bar div { background: #1f3a5f; height: 6px; border-radius: 99px; }
        .late { color: #8e2f2f; font-size: 0.75rem; letter-spacing: 0.04em; text-transform: uppercase; }
        .status-passed, .status-approved, .status-complete, .status-resolved { color: #1e6b45; }
        .status-failed, .status-denied, .status-open { color: #8e2f2f; }
        .status-untested, .status-submitted, .status-in_progress { color: #8a5a12; }
        </style>
        """,
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
