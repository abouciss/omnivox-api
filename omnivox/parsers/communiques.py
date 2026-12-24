"""Léa announcements ("communiqués").

List: on the Léa home page, one div.card-panel per course
  .card-panel-title "201-SN3-RE CALCUL INTÉGRAL", .card-panel-desc "gr. 00006 - …"
  a section whose header reads "Communiqués", with items
    div.communique-date-title-wrapper (onclick OpenCentre('/cvir/comm/Communique.aspx?…'))
      span.left-section "16 déc", span.right-section title (may be cut "…")
    a sibling div.nouveau-communique (title "Non lu") = unread
Opening one (Communique.aspx) marks it read. Page: .TitreAnnonce, .TitreCoursGroupe,
"Publié par <name> le <16 déc 2026>", .Contenu.
"""
from __future__ import annotations

import hashlib
import re

from bs4 import BeautifulSoup

from . import ParseError
from .lea_dates import full_datetime, yearless


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def communique_id(code: str | None, group: str | None, when: str | None, title: str) -> str:
    return hashlib.sha1(f"{code}|{group}|{when}|{title}".encode()).hexdigest()[:16]


def parse_communique_list(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for w in soup.find_all(class_="communique-date-title-wrapper"):
        card = w.find_parent(class_="card-panel")
        title_el = card.find(class_="card-panel-title") if card else None
        head = _t(title_el)
        cm = re.match(r"(\d{3}-\w{3}-\w{2}|\S+)\s+(.*)$", head)
        gm = re.search(r"(?i)(?:gr|group|groupe)\.?\s*(\d+)", _t(card.find(class_="card-panel-desc")) if card else "")
        code, course = (cm.group(1), cm.group(2)) if cm else (None, head or None)
        when_text = _t(w.find(class_="left-section"))
        title = _t(w.find(class_="right-section"))
        when = yearless(when_text)
        url = re.search(r"OpenCentre\('([^']+)'", w.get("onclick") or "")
        out.append({
            "id": communique_id(code, gm.group(1) if gm else None, when, title),
            "course": course,
            "course_code": code,
            "group": gm.group(1) if gm else None,
            "date": when,
            "title": title,
            "title_truncated": title.endswith(("...", "…")),
            "unread": w.parent.find(class_="nouveau-communique") is not None,
            "_url": url.group(1) if url else None,
        })
    if not out and "communique" in html.lower() and "card-panel" not in html:
        raise ParseError("Announcements: Léa home layout not recognised")
    return out


def parse_communique(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    content = soup.find(class_="Contenu")
    title = soup.find(class_="TitreAnnonce")
    if content is None or title is None:
        raise ParseError("Announcement: .TitreAnnonce/.Contenu not found")
    for br in content.find_all("br"):
        br.replace_with("\n")
    for p in content.find_all(["p", "div", "li"]):
        p.insert_after("\n")
    text = "\n".join(" ".join(l.split()) for l in content.get_text().splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    whole = _t(soup)
    by = re.search(r"(?i)(?:publié par|posted by|published by)\s+(.+?)\s+(?:le|on)\s+(\d{1,2}\s+\S+\s+\d{4})", whole)
    return {
        "title": _t(title),
        "course_line": re.split(r"(?i)\s+(?:publié par|posted by|published by)\s", _t(soup.find(class_="TitreCoursGroupe")))[0] or None,
        "author": by.group(1) if by else None,
        "published": full_datetime(by.group(2).replace(" ", "-")) if by else None,
        "body": text,
        "body_html": content.decode_contents().strip(),
    }
