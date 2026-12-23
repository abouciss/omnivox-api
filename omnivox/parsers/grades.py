"""Léa grades (<college>-lea.omnivox.ca/cvir/note/...).

Léa links carry per-session tokens, so we navigate like a browser:
  Léa home --(grades link, e.g. "Notes d'évaluation")--> ListeEvalCVIR.ovx (summary)
  summary: table.tableau-notes, one row per course, course link -> course page
  course page: table.table-notes with tr.tr-header-cat (category), rows with
  td.td-nombre (evaluation), optional comment row after it; table.tb-sommaire.

Visible texts (labels) come from config.Labels so other languages/colleges
can be supported from .env. Structure is found through CSS classes.

Old HTML with unclosed <tr>: rows are taken as "every <tr> whose nearest
<table> is the main table", in document order.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..config import Labels
from . import ParseError


def _t(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _num(s: str | None) -> float | None:
    if not s:
        return None
    m = re.search(r"-?\d+(?:[.,]\d+)?", s)
    return float(m.group(0).replace(",", ".")) if m else None


def _fraction(s: str) -> tuple[float | None, float | None]:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)", s or "")
    if not m:
        return None, None
    return float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", "."))


def _percent(s: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", s or "")
    return float(m.group(1).replace(",", ".")) if m else None


def _starts(label: str, alternatives: tuple[str, ...]) -> bool:
    label = label.strip().lower()
    return any(label.startswith(a.lower()) for a in alternatives)


def _lookup(rows: dict[str, str], alternatives: tuple[str, ...]) -> str:
    return next((v for k, v in rows.items() if _starts(k, alternatives)), "")


def _own_rows(table) -> list:
    return [tr for tr in table.find_all("tr") if tr.find_parent("table") is table]


def find_link(html: str, link_texts: tuple[str, ...]) -> str:
    """href of the first <a> whose text equals one of link_texts (case-insensitive),
    trying the alternatives in order."""
    soup = BeautifulSoup(html, "html.parser")
    links = [(_t(a).lower(), a["href"]) for a in soup.find_all("a", href=True)]
    for wanted in link_texts:
        for text, href in links:
            if text == wanted.lower():
                return href
    raise ParseError(
        "Grades: no link named " + " / ".join(f"'{t}'" for t in link_texts)
        + " on the Léa page. Set LABEL_GRADES_LINK in .env to the exact text of Léa's grades link."
    )


def parse_grades_summary(html: str, labels: Labels) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_="tableau-notes")
    if table is None:
        raise ParseError("Grades summary: table.tableau-notes not found")
    courses = []
    for tr in _own_rows(table):
        link = tr.find("a", href=re.compile(r"ListeEvalCVIR", re.I))
        tds = tr.find_all("td", recursive=False)
        if link is None or len(tds) < 6:
            continue
        name_td = link.find_parent("td")
        code_line = _t(name_td).replace(_t(link), "", 1).strip()
        cm = re.match(r"(\S+)\s*(?:groupe|group|grp|gr)\.?\s*(\S+)", code_line, re.I)
        mark_td, avg_td, abs_td = tds[3], tds[4], tds[5]
        mark, out_of = _fraction(_t(mark_td))
        mark_text = _t(mark_td)
        is_final = any(re.search(rf"\b{re.escape(w)}\b", mark_text, re.I) for w in labels.final_marker)
        has_grade = mark is not None or _percent(mark_text) is not None
        courses.append({
            "course": _t(link),
            "course_code": cm.group(1) if cm else code_line or None,
            "group": cm.group(2) if cm else None,
            "current_mark": mark,
            "out_of": out_of,
            "current_percent": _percent(_t(mark_td)),
            "class_average_percent": _percent(_t(avg_td)),
            "absence_hours": _num(_t(abs_td)),
            "status": "final" if is_final else ("in_progress" if has_grade else "no_grades"),
            "_detail_href": link["href"],
        })
    if not courses:
        raise ParseError("Grades summary: no course rows found")
    return courses


def _extra_row(tr, labels: Labels) -> tuple[str, object] | None:
    """Row under an evaluation: a teacher comment, a bonus line, or something else.
    Returns ("comment", {...}) | ("bonus", {...}) | ("note", text) | None."""
    # only a table that belongs to this row (unclosed <tr>s nest later rows inside)
    inner = next((t for t in tr.find_all("table") if t.find_parent("tr") is tr), None)
    if inner is None:
        return None
    fonts = [f for f in inner.find_all("font") if _t(f) and f.find_parent("table") is inner]
    if not fonts:
        return None
    first = _t(fonts[0])

    # Teacher comment: "<name> a laissé ce commentaire" then the text
    for phrase in labels.comment_by:
        i = first.lower().find(phrase.lower())
        if i >= 0:
            for br in inner.find_all("br"):
                br.replace_with("\n")
            body = "\n".join(f.get_text() for f in fonts[1:])
            body = "\n".join(" ".join(l.split()) for l in body.splitlines())
            body = re.sub(r"\n{3,}", "\n\n", body).strip()
            return ("comment", {"author": first[:i].strip() or None, "text": body})

    # Bonus line: "Boni:" | description | points (or ---)
    if _starts(first, labels.bonus):
        rest = [_t(f) for f in fonts[1:]]
        points = _num(rest[-1]) if rest and re.search(r"\d", rest[-1]) else None
        desc = " ".join(rest[:-1] if len(rest) > 1 else rest) or None
        return ("bonus", {"description": desc, "points": points})

    return ("note", " ".join(_t(f) for f in fonts))


def parse_course_grades(html: str, labels: Labels) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_="table-notes")
    summary = soup.find("table", class_="tb-sommaire")
    if table is None and summary is None:
        raise ParseError("Course grades: table.table-notes not found")

    categories, evaluations = [], []
    current_cat = None
    for tr in _own_rows(table) if table is not None else []:
        if "tr-header-cat" in (tr.get("class") or []):
            name = _t(tr.find("b"))
            info = {_t(r.find_all("td")[0]).rstrip(":"): _t(r.find_all("td")[-1])
                    for r in tr.find_all("tr") if len(r.find_all("td")) >= 2}
            weight = _lookup(info, labels.category_weight)
            yours = _lookup(info, labels.category_your_average)
            current_cat = {
                "name": name,
                "weight_percent": _percent(weight),
                "your_average_percent": _percent(yours),
                "your_points": _fraction(yours)[0],
                "points_out_of": _fraction(yours)[1],
            }
            categories.append(current_cat)
            continue
        num = tr.find("td", class_="td-nombre", recursive=False)
        tds = tr.find_all("td", recursive=False)
        if num is not None and len(tds) >= 6:
            title_td, mark_td, avg_td, weight_td = tds[2], tds[3], tds[4], tds[5]
            title = _t(title_td.find("b")) or _t(title_td)
            date = _t(title_td).replace(title, "", 1).strip() or None
            mark, out_of = _fraction(_t(mark_td))
            avg, _ = _fraction(_t(avg_td))
            weighted, weighted_out_of = _fraction(_t(weight_td).split("%", 1)[-1])
            evaluations.append({
                "category": current_cat["name"] if current_cat else None,
                "title": title,
                "date": date,
                "mark": mark,
                "out_of": out_of,
                "percent": _percent(_t(mark_td)),
                "mark_text": _t(mark_td) if mark is None else None,  # e.g. not graded yet
                "class_average": avg,
                "class_average_percent": round(avg / out_of * 100, 2) if avg is not None and out_of else None,
                "weight_percent": _percent(_t(weight_td)),
                "weighted_points": weighted,
                "weighted_out_of": weighted_out_of,
                "comment": None,
                "bonus": None,
                "notes": [],
            })
            continue
        if evaluations:
            extra = _extra_row(tr, labels)
            if extra:
                kind, value = extra
                ev = evaluations[-1]
                if kind == "note":
                    ev["notes"].append(value)
                elif ev[kind] is None:
                    ev[kind] = value

    result = {"categories": categories, "evaluations": evaluations}
    if summary is not None:
        rows = {}
        for r in summary.find_all("tr"):
            tds = r.find_all("td", recursive=False)
            if len(tds) >= 2:
                rows[_t(tds[-2]).rstrip(":")] = _t(tds[-1])
        cur = _lookup(rows, labels.current_grade)
        fin = _lookup(rows, labels.final_grade_sent)
        result.update({
            "current_mark": _fraction(cur)[0],
            "current_percent": _percent(cur),
            "final_mark": _num(fin) if re.search(r"\d", fin) else None,
            "class_average_percent": _percent(_lookup(rows, labels.class_average)),
            "class_median_percent": _percent(_lookup(rows, labels.class_median)),
        })
    return result
