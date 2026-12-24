"""MIO pages (Module.MIOE).

List:   MioListe.aspx   one <tr id="trN"> per message; unread rows have class
        "newmsg" and <input id="hidIsNewN" value="oui">; the message id is the
        checkbox id minus "chk".
Detail: MioDetail.aspx?m=<id>  fields in .cDe .cA .cDate .cSujet .cBody
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from . import ParseError

MESSAGE_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\d?$")


def _text(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def _list_date(raw: str) -> str:
    """Today's messages show only a time ("16:56"); make it "YYYY-MM-DD 16:56"."""
    if re.fullmatch(r"\d{1,2}:\d{2}", raw):
        return f"{date.today().isoformat()} {raw}"
    return raw


def parse_mio_list(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find(id="lstMIO")
    if table is None:
        raise ParseError("MIO list: table #lstMIO not found (page layout changed?)")
    messages = []
    for tr in table.find_all("tr", id=re.compile(r"^tr\d+$")):
        n = tr["id"][2:]
        chk = tr.find("input", id=re.compile(r"^chk"))
        if chk is None:
            continue
        title = tr.find("td", class_="lsTdTitle")
        subject_el = title.find("em") if title else None
        subject = _text(subject_el)
        if subject_el:
            subject_el.extract()
        is_new = tr.find("input", id=f"hidIsNew{n}")
        sender_type = tr.select_one("td.identityIcon img")
        messages.append({
            "id": chk["id"][3:],
            "sender": _text(tr.select_one("td.name")),
            "sender_type": sender_type.get("alt") if sender_type else None,
            "subject": subject,
            "date": _list_date(_text(tr.select_one("td.date"))),
            "unread": (is_new is not None and is_new.get("value") == "oui")
                      or "newmsg" in (tr.get("class") or []),
            "preview": _text(title),
            "has_attachment": tr.find("td", class_="fileSize") is not None,
            "flagged": tr.find(class_="drapeaux-on") is not None,
            # "À relire" marker: Omnivox's way to show a read message as unread
            "marked_to_reread": tr.find(class_="pastille-relire-on") is not None,
        })
    if not messages and "lstMIO" in html and "tr1" in html:
        raise ParseError("MIO list: rows present but none could be parsed")
    return messages


def parse_mio_message(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    body = soup.find(class_="cBody")
    subject = soup.find(class_="cSujet")
    if body is None or subject is None:
        raise ParseError("MIO message: .cSujet/.cBody not found (page layout changed?)")
    for br in body.find_all("br"):
        br.replace_with("\n")
    text = "\n".join(" ".join(line.split()) for line in body.get_text().splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return {
        "sender": _text(soup.find(class_="cDe")),
        "to": _text(soup.find(class_="cA")),
        "date": _text(soup.find(class_="cDate")),
        "subject": _text(subject),
        "body": text,
        "body_html": body.decode_contents().strip(),
    }
