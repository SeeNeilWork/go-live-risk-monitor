"""Small formatting helpers shared by rules, reports, and the dashboard."""

from __future__ import annotations

from datetime import date, datetime


def format_date(value: date) -> str:
    """Render a date as '1 Jun 2026' so the day and month are hard to swap."""
    return f"{value.day} {value.strftime('%b')} {value.year}"


def format_pct(value: float) -> str:
    rounded = round(value)
    if abs(value - rounded) < 0.05:
        return str(int(rounded))
    return f"{value:.1f}"


def human_status(value: str) -> str:
    return value.replace("_", " ")


def count_phrase(count: int, singular: str, plural: str | None = None) -> str:
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"


def days_phrase(days: int) -> str:
    if days == 0:
        return "go-live day"
    if days == 1:
        return "1 day before go-live"
    if days > 1:
        return f"{days} days before go-live"
    if days == -1:
        return "1 day after go-live"
    return f"{abs(days)} days after go-live"


def checkpoint_label(days: int) -> str:
    if days >= 0:
        return f"T-{days}"
    return f"T+{abs(days)}"


def parse_date(value: object, field_name: str) -> date:
    from golive_watch.errors import SnapshotError

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise SnapshotError(
                f"{field_name} is {value!r}. Use an ISO date, like 2026-06-15."
            ) from exc
    raise SnapshotError(f"{field_name} is missing a date.")
