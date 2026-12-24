"""Léa course documents (<college>-lea.omnivox.ca/cvir/ddle/).

  Léa home --(link "Documents de cours")--> SommaireDocuments.aspx
    one row per course: a.DisDoc_Sommaire_NomCours (link to the course list),
    span.DisDoc_Sommaire_NoGroupe ("CODE gr. 00001"), latest documents, count
  ListeDocuments.aspx (one course)
    td.DisDoc_TitreCategorie            category heading
    tr#doc<guid>                        one document:
      a.lblTitreDocumentDansListe        title (link VisualiseDocument.aspx, or
                                         VisualiseVideo.aspx for videos)
      .lblTitreDocumentDansListe-Description
      .date-doc                          "depuis le 23 aoû 2026"
      .colVoirTelecharger img[title]     "file name.docx (217 Ko)"
      .classeEtoileNouvDoc               star = not downloaded yet
  (summary: img DDLE_DocumentNonVisualise.gif = course has new documents)
Downloading a document removes its star (Omnivox counts it as retrieved).
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from . import ParseError
from .schedule import MONTHS

DOC_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _date(text: str) -> str | None:
    m = re.search(r"(\d{1,2})\s+([^\W\d_]+)\.?\s+(\d{4})", text or "")
    if not m:
        return None
    month = MONTHS.get(m.group(2).lower()[:4]) or MONTHS.get(m.group(2).lower()[:3])
    return date(int(m.group(3)), month, int(m.group(1))).isoformat() if month else None


def _code_group(text: str) -> tuple[str | None, str | None]:
    m = re.search(r"(\S+)\s+(?:groupe|group|grp|gr)\.?\s*(\S+)", text or "", re.I)
    return (m.group(1), m.group(2)) if m else (None, None)


def parse_documents_summary(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", class_="DisDoc_Sommaire_NomCours")
    if not links:
        if "SommaireDocuments" in html or "DisDoc" in html:
            return []
        raise ParseError("Documents summary: no course rows (a.DisDoc_Sommaire_NomCours) found")
    out, seen = [], set()
    for link in links:
        tr = link.find_parent("tr")
        if id(tr) in seen:
            continue  # a row has 2 links: the name, and the "new documents" icon
        seen.add(id(tr))
        a = next((x for x in tr.find_all("a", class_="DisDoc_Sommaire_NomCours") if _t(x)), link)
        tds = tr.find_all("td", recursive=False)
        code, group = _code_group(_t(tr.find(class_="DisDoc_Sommaire_NoGroupe")))
        latest = tr.find(class_="DisDoc_Sommaire_DerniersDocument")
        if latest:
            for br in latest.find_all("br"):
                br.replace_with("\n")
        count = re.search(r"\d+", _t(tds[2])) if len(tds) > 2 else None
        out.append({
            "course": _t(a),
            "course_code": code,
            "group": group,
            "document_count": int(count.group(0)) if count else None,
            "latest": [" ".join(x.split()) for x in (latest.get_text() if latest else "").split("\n") if x.strip()],
            # icon DDLE_DocumentNonVisualise.gif = some documents not downloaded yet
            "has_new": tr.find("img", src=re.compile(r"(?i)NonVisualise|etoile|star")) is not None,
            "_href": a["href"],
        })
    return out


def parse_course_documents(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    rows = soup.find_all("tr", id=re.compile(r"^doc[0-9a-fA-F-]{36}$"))
    if not rows and soup.find(class_="lblTitreDocumentDansListe") is not None:
        raise ParseError("Course documents: document rows (tr#doc<id>) not found")
    docs = []
    for tr in rows:
        title_a = tr.find("a", class_="lblTitreDocumentDansListe")
        open_a = tr.select_one(".colVoirTelecharger a") or title_a
        link = (open_a.get("href") or "") if open_a else ""
        onclick = (open_a.get("onclick") or "") if open_a else ""
        is_video = "VisualiseVideo" in link + onclick
        icon = tr.select_one(".colVoirTelecharger img[title]")
        file_title = icon.get("title", "") if icon else ""
        fm = re.match(r"^(.*?)\s*\(([\d.,\s]+\s*[KMG]?[oB]\w*)\)\s*$", file_title)
        cat = tr.find_previous("td", class_="DisDoc_TitreCategorie")
        docs.append({
            "id": tr["id"][3:],
            "category": _t(cat) or None,
            "title": _t(title_a),
            "description": _t(tr.find(class_="lblTitreDocumentDansListe-Description")) or None,
            "available_since": _date(_t(tr.find(class_="date-doc"))),
            "kind": "video" if is_video else "file",
            "file_name": (fm.group(1) if fm else file_title) or None,
            "size": fm.group(2) if fm else None,
            "new": tr.find(class_="classeEtoileNouvDoc") is not None,
            "_href": None if is_video else link or None,
        })
    return docs
