"""Cancelled classes (/intr/Module/CoursAnnules/Liste.aspx).

Built from the page's stylesheet (CoursAnnules.css); a populated list has NOT
been seen yet (the list was empty during the holidays), so this parser is
deliberately tolerant and always returns each item's full text.

  #CoursAnnuleDefault                 container
    .Gen_Alert_Success / .aucunCours  "no cancelled class" notice
    h2.titre                          day heading (assumed: the date)
    div[data-type=item]               one cancellation; .isCoursEtudiant = one of
                                      the student's own courses
      .periode(.nouveau)                .nouveau = recently added
        .infoHoraire (+ .local)         time, and room
        h3                              course (title / code)
        .professeur                     teacher
        .divCommentaire                 teacher's message
        .source .heure                  when it was posted
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from bs4 import BeautifulSoup

from . import ParseError

MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
COURSE_CODE = re.compile(r"\b\d{3}-[0-9A-Z]{3}-[0-9A-Z]{2}\b")
TIME = re.compile(r"\b(\d{1,2})\s*[:h]\s*(\d{2})\b")


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def heading_date(text: str, today: date | None = None) -> str | None:
    """'Lundi 12 janvier 2027', 'Monday, January 12, 2027', "Aujourd'hui", 'Demain'…"""
    today = today or date.today()
    low = text.lower()
    if re.search(r"aujourd|today", low):
        return today.isoformat()
    if re.search(r"demain|tomorrow", low):
        return (today + timedelta(days=1)).isoformat()
    m = re.search(r"(\d{1,2})(?:er)?\s+([a-zéû]+)\s*,?\s*(\d{4})?", low) or None
    if m and m.group(2) in MONTHS:
        day, month, year = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3) or today.year)
        return date(year, month, day).isoformat()
    m = re.search(r"([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})?", low)
    if m and m.group(1) in MONTHS:
        return date(int(m.group(3) or today.year), MONTHS[m.group(1)], int(m.group(2))).isoformat()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", low)
    return m.group(0) if m else None


def parse_cancellations(html: str, today: date | None = None) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find(id="CoursAnnuleDefault")
    if root is None:
        raise ParseError("Cancelled classes: #CoursAnnuleDefault not found (page layout changed?)")
    items = root.select('div[data-type="item"]') or root.select(".periode")
    if not items:
        if root.select(".Gen_Alert_Success, .aucunCours, .msgAucunCours") or "aucun" in _t(root).lower():
            return []
        raise ParseError("Cancelled classes: no list and no 'no cancellation' notice found")
    out = []
    for item in items:
        if item.find_parent(attrs={"data-type": "item"}) is not None:
            continue  # nested; handled with its parent
        classes = set(item.get("class") or [])
        periode = item if "periode" in classes else (item.select_one(".periode") or item)
        heading = item.find_previous("h2", class_="titre")
        info = periode.select_one(".infoHoraire")
        room = periode.select_one(".infoHoraire .local")
        room_text = _t(room) or None
        time_text = _t(info).replace(room_text or "", "").strip() if info else ""
        times = ["%02d:%s" % (int(h), mi) for h, mi in TIME.findall(time_text)]
        course = _t(periode.find("h3"))
        teacher_el = periode.select_one(".professeur")
        comment = periode.select_one(".divCommentaire")
        posted = periode.select_one(".source .heure")
        full = _t(item)
        code = COURSE_CODE.search(course) or COURSE_CODE.search(full)
        group = re.search(r"(?i)\b(?:groupe|group|grp|gr)\.?\s*(\d{2,5})\b", full)
        out.append({
            "date": heading_date(_t(heading), today) if heading else None,
            "date_text": _t(heading) or None,
            "start_time": times[0] if times else None,
            "end_time": times[1] if len(times) > 1 else None,
            "time_text": time_text or None,
            "room": room_text,
            "course": course or None,
            "course_code": code.group(0) if code else None,
            "group": group.group(1) if group else None,
            "teacher": _t(teacher_el) or None,
            "comment": _t(comment) or None,
            "posted": _t(posted) or None,
            "is_mine": "isCoursEtudiant" in classes,
            "new": "nouveau" in (periode.get("class") or []),
            "text": full,
        })
    return out
