"""Date helpers for Léa pages ("03-sep-2026 à 13:00", "lun 14 sep", "16 déc")."""
from __future__ import annotations

import re
from datetime import date

from .schedule import MONTHS


def month(name: str) -> int | None:
    n = (name or "").lower().rstrip(".")
    return MONTHS.get(n[:4]) or MONTHS.get(n[:3])


def full_datetime(text: str) -> str | None:
    """'03-sep-2026 à 13:00' or '02-sep-2026 à 23:24' -> '2026-09-03T13:00'."""
    m = re.search(r"(\d{1,2})[-\s]([^\W\d_]+)\.?[-\s](\d{4})(?:\s*(?:à|at|a)?\s*(\d{1,2}):(\d{2}))?", text or "")
    if not m or not month(m.group(2)):
        return None
    d = date(int(m.group(3)), month(m.group(2)), int(m.group(1))).isoformat()
    return f"{d}T{int(m.group(4)):02d}:{m.group(5)}" if m.group(4) else d


def yearless(text: str, year: int | None = None, today: date | None = None) -> str | None:
    """'lun 14 sep' / '16 déc' -> ISO date. With `year`, use it; otherwise
    pick the most recent such date not after today (Léa lists past items)."""
    m = re.search(r"(\d{1,2})\s+([^\W\d_]+)", text or "")
    if not m or not month(m.group(2)):
        return None
    mo, dd = month(m.group(2)), int(m.group(1))
    if year is None:
        today = today or date.today()
        year = today.year if (mo, dd) <= (today.month, today.day) else today.year - 1
    return date(year, mo, dd).isoformat()
