"""Exam schedule (student portal, /estd/hrex/Examen.ovx).

Same semester picker as the class schedule (select AnSession, view-only POST).
The result page lists, under date headings (<b><font size=3>Vendredi 18
décembre 2026</font></b>), one row per exam:
  left cell:  <b>15:00 à 18:00</b> Local Y-248-S12 <i>Cet examen s'effectue en présentiel.</i>
  right cell: <title><br>Cours: 202-SN1-RE gr. 00015<br>Enseignant: <a>Last, First</a>
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from .cancellations import heading_date

_TIME = re.compile(r"(\d{1,2}:\d{2})\s*(?:à|a|to|-|–)\s*(\d{1,2}:\d{2})", re.I)
_CODE = re.compile(r"(?i)(?:cours|course)\s*:?\s*(\S+)\s+(?:groupe|group|grp|gr)\.?\s*(\S+)")
_TEACHER = re.compile(r"(?i)(?:enseignant\(?e?\)?|teacher|instructor)\s*:\s*(.+)$")
_ROOM = re.compile(r"(?i)\b(?:local|room|salle)\s+(\S+)")


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _lines(el) -> list[str]:
    for br in el.find_all("br"):
        br.replace_with("\n")
    return [" ".join(x.split()) for x in el.get_text().split("\n") if x.strip()]


def _first_last(name: str) -> str:
    last, sep, first = name.partition(",")
    return f"{first.strip()} {last.strip()}".strip() if sep else name.strip()


def parse_exams(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    exams = []
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 2:
            continue
        left, right = tds[0], tds[1]
        m = _TIME.search(_t(left.find("b")) or "")
        if not m:
            continue
        # date: the closest heading before this row that reads as a date
        when = None
        for heading in tr.find_all_previous("font", attrs={"size": "3"}):
            when = heading_date(_t(heading))
            if when:
                break
        mode = left.find("i")
        room = _ROOM.search(_t(left))
        lines = _lines(right)
        code = next((_CODE.search(l) for l in lines if _CODE.search(l)), None)
        teacher_line = next((l for l in lines if _TEACHER.search(l)), None)
        teacher_link = right.find("a")
        teacher = _t(teacher_link) if teacher_link else (_TEACHER.search(teacher_line).group(1) if teacher_line else "")
        title = next((l for l in lines if not _CODE.search(l) and not _TEACHER.search(l)), None)
        exams.append({
            "date": when,
            "start": m.group(1).zfill(5),
            "end": m.group(2).zfill(5),
            "room": room.group(1) if room else None,
            "mode": _t(mode) or None,
            "course": title,
            "course_code": code.group(1) if code else None,
            "group": code.group(2) if code else None,
            "teacher": _first_last(teacher) if teacher else None,
        })
    exams.sort(key=lambda e: (e["date"] or "9999", e["start"]))
    return exams
