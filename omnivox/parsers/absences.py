"""Léa absences (…/cvir/abse/Notes.ovx, link "Liste de mes absences").

One table: tr.row-cours starts a course (td.nom-cours: name + "CODE gr.NNNNN",
and its first absence: "lun 14 sep" | hours), following rows are more
absences (date | hours), tr.tb-abs-par-cours-total gives the total. A course
without absence shows "-" | "-".
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from . import ParseError
from .lea_dates import yearless


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _num(s: str) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", s or "")
    return float(m.group(0).replace(",", ".")) if m else None


def parse_absences(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    first = soup.find("tr", class_="row-cours")
    if first is None:
        raise ParseError("Absences: no course rows (tr.row-cours) found")
    session = re.search(r"(?i)(?:session|semester)\s+([^\W\d_]+\.?\s+(\d{4}))", _t(soup))
    year = int(session.group(2)) if session else None
    table = first.find_parent("table")
    courses, cur = [], None
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        classes = tr.get("class") or []
        tds = tr.find_all("td", recursive=False)
        if "row-cours" in classes:
            name_td = tr.find("td", class_="nom-cours")
            fonts = name_td.find_all("font") if name_td else []
            title = _t(fonts[0]) if fonts else _t(name_td)
            code_line = _t(fonts[1]) if len(fonts) > 1 else ""
            cm = re.match(r"(\S+)\s*(?:groupe|group|grp|gr)\.?\s*(\S+)", code_line, re.I)
            cur = {"course": title, "course_code": cm.group(1) if cm else None,
                   "group": cm.group(2) if cm else None, "total_hours": 0.0, "absences": []}
            courses.append(cur)
            cells = [td for td in tds if "nom-cours" not in (td.get("class") or [])][1:]
        elif "tb-abs-par-cours-total" in classes:
            if cur is not None:
                cur["total_hours"] = _num(_t(tds[-1])) or 0.0
            continue
        else:
            cells = tds
        if cur is None or len(cells) < 2:
            continue
        when, hours = _t(cells[0]), _t(cells[1])
        if when and when != "-" and _num(hours) is not None:
            cur["absences"].append({"date": yearless(when, year), "date_text": when, "hours": _num(hours)})
    for c in courses:  # courses with a single absence have no "Total" row
        if not c["total_hours"]:
            c["total_hours"] = round(sum(a["hours"] for a in c["absences"]), 2)
    return {"session": session.group(1) if session else None, "courses": courses}
