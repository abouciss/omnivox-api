"""Class schedule (student portal, /estd/hrre/).

Pages, in the order the browser goes through them:
  Horaire.ovx          semester picker: <select name="AnSession"> (YYYYS codes,
                       S: 1 winter, 2 summer, 3 fall), form POST picks one;
                       if not published yet: a table.tbAvertissement notice
  VisualiseHoraire.ovx weekly grid as an *image* (not parseable) + a link to
                       VersionImp.ovx (printable versions)
  VersionImp.ovx       form; TypeHor=ABREGE gives the "short" semester schedule:
                       a table listing each course and its weekly meetings as text:
                         "<n>" | "<title>"
                         "<CODE> gr.<group>, prof.: <teacher> du <24-aoû> au <15-déc>"
                         "Lun 08:00 - 10:00, local IB-U-209 (Théorie)"
Accepts French or English day/month names.
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from . import ParseError

DAYS = {
    "lun": "monday", "mar": "tuesday", "mer": "wednesday", "jeu": "thursday",
    "ven": "friday", "sam": "saturday", "dim": "sunday",
    "mon": "monday", "tue": "tuesday", "wed": "wednesday", "thu": "thursday",
    "fri": "friday", "sat": "saturday", "sun": "sunday",
}
DAY_ORDER = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {
    "jan": 1, "fév": 2, "fev": 2, "feb": 2, "mar": 3, "avr": 4, "apr": 4, "mai": 5, "may": 5,
    "juin": 6, "jun": 6, "juil": 7, "jul": 7, "aoû": 8, "aou": 8, "aug": 8, "sep": 9,
    "oct": 10, "nov": 11, "déc": 12, "dec": 12,
}

_COURSE_LINE = re.compile(
    r"^(?P<code>\S+)\s+(?:groupe|group|grp|gr)\.?\s*(?P<group>[^,\s]+)"
    r"(?:,\s*(?:prof|teacher|instructor)\.?\s*:?\s*(?P<teacher>.*?))?"
    r"\s+(?:du|from)\s+(?P<start>\S+)\s+(?:au|to)\s+(?P<end>\S+)\s*$", re.I)
_MEETING = re.compile(
    r"^(?P<day>[A-Za-zéû]{3})\w*\.?\s+(?P<start>\d{1,2}:\d{2})\s*-\s*(?P<end>\d{1,2}:\d{2})"
    r"(?:\s*,\s*(?:local|room|salle)\s*(?P<room>[^()]+?))?\s*(?:\((?P<kind>[^)]+)\))?\s*$", re.I)


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def session_year(code: str) -> int | None:
    return int(code[:4]) if re.fullmatch(r"\d{5}", code or "") else None


def _date(text: str, year: int | None) -> str | None:
    m = re.match(r"(\d{1,2})-([^\W\d_]+)", text or "")
    if not m or year is None:
        return None
    month = MONTHS.get(m.group(2).lower()[:4]) or MONTHS.get(m.group(2).lower()[:3])
    return date(year, month, int(m.group(1))).isoformat() if month else None


def parse_session_picker(html: str) -> tuple[str, list[dict]]:
    """Form action and the semesters offered: [{code, name, selected}]."""
    soup = BeautifulSoup(html, "html.parser")
    select = soup.find("select", attrs={"name": "AnSession"})
    form = select.find_parent("form") if select else None
    if select is None or form is None:
        raise ParseError("Schedule: semester picker (select AnSession) not found")
    # <option> tags aren't closed on this page; read value + its own text
    sessions = []
    for opt in select.find_all("option"):
        own = "".join(s for s in opt.find_all(string=True, recursive=False)).strip()
        sessions.append({"code": opt.get("value"), "name": " ".join(own.split()),
                         "selected": opt.has_attr("selected")})
    return form.get("action", ""), sessions


def unavailable_notice(html: str) -> str | None:
    """Text of the 'schedule not available yet' notice, if the page shows one."""
    notice = BeautifulSoup(html, "html.parser").find("table", class_="tbAvertissement")
    if notice is None:
        return None
    text = _t(notice)
    return re.sub(r"^(ATTENTION|WARNING)\s*", "", text).strip() or "Not available yet"


def find_printable_link(html: str) -> str:
    m = re.search(r"FaireQueryString\('([^']*VersionImp[^']*)'", html)
    if not m:
        raise ParseError("Schedule: link to the printable version (VersionImp.ovx) not found")
    return m.group(1)


def printable_form(html: str) -> tuple[str, dict]:
    """Action and fields of the printable-version form, set to the short format."""
    soup = BeautifulSoup(html, "html.parser")
    radio = soup.find("input", attrs={"name": "TypeHor"})
    form = radio.find_parent("form") if radio else None
    if form is None:
        raise ParseError("Schedule: printable-version form (TypeHor) not found")
    data = {i["name"]: i.get("value", "") for i in form.find_all("input")
            if i.get("name") and (i.get("type") or "").lower() == "hidden"}
    data["TypeHor"] = "ABREGE"
    return form.get("action", ""), data


def parse_short_schedule(html: str, session_code: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    year = session_year(session_code)
    # the course list: rows whose first cell is a number and second a title
    courses, current = [], None
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td", recursive=False)
        texts = [_t(td) for td in tds]
        if len(tds) >= 2 and re.fullmatch(r"\d+", texts[0]) and texts[1] and tr.find(class_="FontTitreColonne"):
            current = {"number": int(texts[0]), "title": texts[1], "course_code": None, "group": None,
                       "teacher": None, "start_date": None, "end_date": None, "meetings": []}
            courses.append(current)
            continue
        if current is None:
            continue
        line = next((t for t in texts if t), "")
        if not line or tr.find("table"):
            continue
        m = _COURSE_LINE.match(line)
        if m and current["course_code"] is None:
            current.update(course_code=m["code"], group=m["group"], teacher=(m["teacher"] or "").strip() or None,
                           start_date=_date(m["start"], year), end_date=_date(m["end"], year))
            continue
        mm = _MEETING.match(line)
        if mm and mm["day"].lower() in DAYS:
            current["meetings"].append({
                "day": DAYS[mm["day"].lower()],
                "start": mm["start"].zfill(5), "end": mm["end"].zfill(5),
                "room": (mm["room"] or "").strip() or None,
                "kind": (mm["kind"] or "").strip() or None,
            })
    if not courses:
        raise ParseError("Schedule: no course found in the short-format schedule")
    # entries without dates (e.g. "Dîner - Examens Communs") get the semester's span
    starts = [c["start_date"] for c in courses if c["start_date"]]
    ends = [c["end_date"] for c in courses if c["end_date"]]
    for c in courses:
        if c["start_date"] is None and starts:
            c["start_date"] = min(starts)
        if c["end_date"] is None and ends:
            c["end_date"] = max(ends)
    week = sorted(
        ({"day": m["day"], "start": m["start"], "end": m["end"], "room": m["room"], "kind": m["kind"],
          "title": c["title"], "course_code": c["course_code"], "group": c["group"], "teacher": c["teacher"],
          "start_date": c["start_date"], "end_date": c["end_date"]}
         for c in courses for m in c["meetings"]),
        key=lambda x: (DAY_ORDER.index(x["day"]), x["start"]),
    )
    return {"courses": courses, "week": week}
