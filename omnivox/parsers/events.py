"""Calendar web part on the Omnivox home page (/intr/).

Each day is <div class="bloc-jour" data-date="START|END">, each event a
<div class="evenement" data-cat=.. data-type=.. data-state=..> holding a hidden
<div class="modal-data" data-titre data-heure data-local data-description
data-nom-categorie data-lien-externe>.

data-nom-categorie looks like "Travail à remettre<br><span>Course<br>CODE gr. 00001</span>".
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from . import ParseError

# Human-readable names for data-cat
CATEGORIES = {
    "LEA": "Léa",
    "EXAMEN": "Exam",
    "COURS": "Class",
    "CALSCOLAIRE": "School calendar",
    "RENDEZVOUS": "Appointment",
    "COMMUNAUTE": "Community",
}
# data-type for Léa items
LEA_TYPES = {"TRAV": "assignment", "EVAL": "evaluation", "EVLEA": "class_event"}


def _clean(s: str | None) -> str:
    return " ".join((s or "").split())


def _parts(html_fragment: str) -> list[str]:
    text = re.sub(r"<br\s*/?>", "\n", html_fragment or "", flags=re.I)
    frag = BeautifulSoup(text, "html.parser")
    for t in frag.find_all(["svg", "title", "use"]):  # icon labels, not content
        t.decompose()
    out = []
    for p in (_clean(x) for x in frag.get_text("\n").split("\n")):
        if p and (not out or out[-1] != p):
            out.append(p)
    return out


def _times(heure: str) -> tuple[str | None, str | None]:
    found = re.findall(r"\d{1,2}:\d{2}", heure or "")
    return (found[0] if found else None, found[1] if len(found) > 1 else None)


def cat_is_class(ev) -> bool:
    return ev.get("data-cat") == "COURS"


def parse_events(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    cal = soup.select_one(".calendar-list")
    if cal is None:
        raise ParseError("Events: calendar (.calendar-list) not found on the home page")
    events = []
    for day in cal.select("div.bloc-jour"):
        start, _, end = (day.get("data-date") or "").partition("|")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
            continue
        for ev in day.select("div.evenement"):
            m = ev.find(class_="modal-data")
            if m is None:
                continue
            label = _parts(m.get("data-nom-categorie"))
            kind = label[0] if label else ""
            course = code = group = None
            rest = label[1:]
            if rest and re.search(r"\d{3}-\w{3}-\w{2}", rest[-1]):
                cm = re.match(r"(\S+)(?:\s+(?:groupe|group|grp|gr)\.?\s*(\S+))?", rest[-1], re.I)
                code, group = cm.group(1), cm.group(2)
                rest = rest[:-1]
            if rest:
                course = rest[0]
            elif cat_is_class(ev):
                course = _clean(m.get("data-titre"))
            weight = re.search(r"\((\d+(?:[.,]\d+)?)\s*%\)", kind)
            t_start, t_end = _times(m.get("data-heure"))
            link = m.get("data-lien-externe") or None
            cat, typ = ev.get("data-cat", ""), ev.get("data-type", "")
            events.append({
                "date": start,
                "end_date": end if end and end != start else None,
                "start_time": t_start,
                "end_time": t_end,
                "title": _clean(m.get("data-titre")),
                "category": cat,
                "category_name": CATEGORIES.get(cat, cat),
                "type": LEA_TYPES.get(typ, typ) if cat == "LEA" else typ,
                "kind": re.sub(r"\s*\(\d+(?:[.,]\d+)?\s*%\)", "", kind) or None,
                "weight_percent": float(weight.group(1).replace(",", ".")) if weight else None,
                "course": course,
                "course_code": code,
                "group": group,
                "location": ", ".join(_parts(m.get("data-local"))) or None,
                "description": "\n".join(_parts(m.get("data-description"))) or None,
                "past": ev.get("data-state") == "passee",
                "url": urljoin(base_url + "/", link) if link else None,
            })
    if not events and "bloc-jour" in html:
        raise ParseError("Events: calendar found but no event could be parsed")
    return events
