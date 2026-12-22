"""Date helpers. Exchange APIs use half a dozen date formats."""

from __future__ import annotations

from datetime import date, datetime, timedelta

_FORMATS = (
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
    "%d-%b-%Y %H:%M:%S",
    "%d-%b-%Y %H:%M",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d %b %Y",
)


def parse_dt(value: str | None) -> datetime | None:
    """Parse any exchange date or datetime string; None when it cannot."""
    if not value:
        return None
    text = str(value).strip()
    # BSE sends fractional seconds with 1-3 digits; NSE sometimes upper-cases months.
    if "T" in text and "." in text:
        head, frac = text.split(".", 1)
        text = f"{head}.{frac[:6].ljust(6, '0')}"
    for candidate in (text, text.title()):
        for fmt in _FORMATS:
            try:
                return datetime.strptime(candidate, fmt)
            except ValueError:
                continue
    return None


def iso(value: str | None) -> str | None:
    dt = parse_dt(value)
    return dt.isoformat(timespec="seconds") if dt else None


def iso_date(value: str | None) -> str | None:
    dt = parse_dt(value)
    return dt.date().isoformat() if dt else None


def chunks(start: date, end: date, days: int) -> list[tuple[date, date]]:
    """Split [start, end] into consecutive windows of at most `days` days."""
    out = []
    cur = start
    while cur <= end:
        nxt = min(end, cur + timedelta(days=days - 1))
        out.append((cur, nxt))
        cur = nxt + timedelta(days=1)
    return out


def years_ago(n: int, today: date | None = None) -> date:
    today = today or date.today()
    try:
        return today.replace(year=today.year - n)
    except ValueError:  # 29 Feb
        return today.replace(year=today.year - n, day=28)
