"""Léa assignments ("Travaux").

  Léa home --(link "Travaux")--> SommaireTravaux.aspx: one row per course,
    a.RemTrav_Sommaire_NomCours (course link; a 2nd one holds the icons),
    .RemTrav_Sommaire_NoGroupe, .RemTrav_Sommaire_ProchainsTravaux (next due),
    .RemTrav_Sommaire_NbEnonces (number of assignment statements)
    icons: RTRV_TravailNonVisualise.gif = a statement not opened yet,
           remtrav_nouv_corr.gif = a corrected copy not picked up yet
  ListeTravauxEtu.aspx (one course): td.TitreCategorie rows (category), then
    one row per assignment: title link (OpenCentre('DepotTravail.aspx…'),
    opening it counts the statement as retrieved), due "03-sep-2026 à 13:00"
    + .RemTrav_Sommaire_ProchainsTravauxDesc ("via Léa"), and the submissions:
    a[href*=ReadDepotEtudiant.aspx/<stamp>_<file>] "Remis le 02-sep-2026 à 23:24".
"""
from __future__ import annotations

import re
from urllib.parse import unquote

from bs4 import BeautifulSoup

from . import ParseError
from .lea_dates import full_datetime


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _code_group(text: str):
    m = re.search(r"(\S+)\s+(?:groupe|group|grp|gr)\.?\s*(\S+)", text or "", re.I)
    return (m.group(1), m.group(2)) if m else (None, None)


def parse_assignments_summary(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", class_="RemTrav_Sommaire_NomCours")
    if not links:
        raise ParseError("Assignments summary: no course rows (a.RemTrav_Sommaire_NomCours) found")
    out, seen = [], set()
    for link in links:
        tr = link.find_parent("tr")
        if id(tr) in seen:
            continue
        seen.add(id(tr))
        a = next((x for x in tr.find_all("a", class_="RemTrav_Sommaire_NomCours") if _t(x)), link)
        code, group = _code_group(_t(tr.find(class_="RemTrav_Sommaire_NoGroupe")))
        count = re.search(r"\d+", _t(tr.find(class_="RemTrav_Sommaire_NbEnonces")))
        nxt = _t(tr.find(class_="RemTrav_Sommaire_ProchainsTravaux"))
        out.append({
            "course": _t(a),
            "course_code": code,
            "group": group,
            "assignment_count": int(count.group(0)) if count else 0,
            "next_due_text": None if nxt.strip("- ") == "" else nxt,
            "has_unopened": tr.find("img", src=re.compile(r"(?i)NonVisualise")) is not None,
            "has_new_correction": tr.find("img", src=re.compile(r"(?i)corr")) is not None,
            "_href": a["href"],
        })
    return out


def parse_course_assignments(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", onclick=re.compile(r"DepotTravail"))
    out = []
    for a in links:
        tr = a.find_parent("tr")
        tds = tr.find_all("td", recursive=False)
        cat = tr.find_previous("td", class_="TitreCategorie")
        due_td = tds[2] if len(tds) > 2 else None
        mode = due_td.find(class_="RemTrav_Sommaire_ProchainsTravauxDesc") if due_td else None
        due_text = _t(due_td.find("span")) if due_td and due_td.find("span") else _t(due_td)
        submissions, seen = [], set()
        for s in tr.find_all("a", href=re.compile(r"ReadDepotEtudiant", re.I)):
            href = s["href"].split("?")[0]
            if href in seen:
                continue
            seen.add(href)
            fname = unquote(href.rsplit("/", 1)[-1])
            fname = re.sub(r"^\d{14}_", "", fname)
            submissions.append({"submitted_at": full_datetime(_t(s)), "file_name": fname})
        out.append({
            "category": _t(cat) or None,
            "title": _t(a),
            "due": full_datetime(due_text),
            "due_text": due_text or None,
            "submission_mode": _t(mode) or None,
            "submitted": bool(submissions),
            "submissions": submissions,
            "statement_not_opened": tr.find("img", src=re.compile(r"(?i)NonVisualise")) is not None,
            "new_correction": tr.find("img", src=re.compile(r"(?i)corr")) is not None,
        })
    if not out and soup.find(class_="TitreCategorie") is not None and "DepotTravail" in html:
        raise ParseError("Course assignments: rows not recognised")
    return out
