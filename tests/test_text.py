from datetime import date

import pytest

from golive_watch.text import (
    checkpoint_label,
    count_phrase,
    days_phrase,
    format_date,
    format_pct,
    human_status,
    parse_date,
)


def test_dates_and_counts():
    assert format_date(date(2026, 6, 1)) == "1 Jun 2026"
    assert format_pct(70) == "70"
    assert format_pct(70.83) == "70.8"
    assert human_status("in_progress") == "in progress"
    assert count_phrase(1, "blocking item") == "1 blocking item"
    assert count_phrase(2, "blocking item") == "2 blocking items"
    assert days_phrase(0) == "go-live day"
    assert days_phrase(1) == "1 day before go-live"
    assert days_phrase(14) == "14 days before go-live"
    assert days_phrase(-1) == "1 day after go-live"
    assert days_phrase(-4) == "4 days after go-live"
    assert checkpoint_label(3) == "T-3"
    assert checkpoint_label(-2) == "T+2"
    assert parse_date(date(2026, 6, 15), "when") == date(2026, 6, 15)
    assert parse_date("2026-06-15", "when") == date(2026, 6, 15)
    with pytest.raises(ValueError, match="ISO"):
        parse_date("June", "when")
    with pytest.raises(ValueError, match="missing"):
        parse_date(None, "when")
