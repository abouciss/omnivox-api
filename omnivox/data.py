"""Fetch + parse into an in-memory store.

Only the background scheduler calls refresh_*(); API endpoints read the stored
copy and never contact Omnivox (except /mio/{id} the first time a given
already-read message is opened; its body is then kept).
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urljoin

import requests

from .client import OmnivoxClient, SessionExpired
from .config import Settings
from .parsers import ParseError
from .parsers.absences import parse_absences
from .parsers.assignments import parse_assignments_summary, parse_course_assignments
from .parsers.cancellations import parse_cancellations
from .parsers.communiques import parse_communique, parse_communique_list
from .parsers.documents import DOC_ID, parse_course_documents, parse_documents_summary
from .parsers.events import parse_events
from .parsers.exams import parse_exams
from .parsers.grades import find_link, parse_course_grades, parse_grades_summary
from .parsers.schedule import (find_printable_link, parse_session_picker, parse_short_schedule,
                               printable_form, unavailable_notice)
from .parsers.mio import MESSAGE_ID, parse_mio_list, parse_mio_message

log = logging.getLogger("omnivox.data")

ABSENCES_MAX_AGE = 3600  # absences change rarely
COURSE_DETAIL_MAX_AGE = 6 * 3600  # re-read unchanged course pages this often
SCHEDULE_MAX_AGE = 6 * 3600       # schedules rarely change
_JS_REDIRECT = re.compile(r"location\.replace\(decodeURIComponent\('([^']+)'\)\)")


class UnreadMessageRefused(Exception):
    pass


class NotFound(Exception):
    pass


class NotAllowed(Exception):
    """The request would change something on Omnivox that the settings forbid."""


class NotReady(Exception):
    """No data loaded yet for this endpoint (first refresh pending or failed)."""


@dataclass
class Dataset:
    name: str
    data: Any = None
    updated: float | None = None      # last successful refresh
    error: str | None = None          # error of the last attempt, if it failed
    last_attempt: float | None = None

    def get(self):
        if self.data is None:
            raise NotReady(self.error or f"{self.name}: first refresh still running, try again shortly")
        return self.data


def describe(e: Exception) -> str:
    if isinstance(e, ParseError):
        return f"Could not read the Omnivox page: {e}"
    if isinstance(e, SessionExpired):
        return str(e)
    if isinstance(e, requests.RequestException):
        return f"Omnivox unreachable: {e.__class__.__name__}"
    return f"Unexpected error: {e.__class__.__name__}: {e}"


class Store:
    def __init__(self, client: OmnivoxClient, settings: Settings):
        self.c, self.s = client, settings
        self.mio = Dataset("mio")
        self.events = Dataset("events")
        self.grades = Dataset("grades")
        self.schedule = Dataset("schedule")
        self.cancellations = Dataset("cancellations")
        self.exams = Dataset("exams")
        self.documents = Dataset("documents")
        self.assignments = Dataset("assignments")
        self.communiques = Dataset("communiques")
        self.absences = Dataset("absences")
        self._assign_cache: dict[tuple, dict] = {}
        self._communique_bodies: dict[str, dict] = {}
        self._docs_cache: dict[tuple, dict] = {}
        self._bodies: dict[str, dict] = {}   # message id -> parsed message
        self._course_cache: dict[str, dict] = {}

    def datasets(self) -> list[Dataset]:
        return [self.mio, self.events, self.grades, self.schedule, self.exams, self.cancellations, self.documents,
                self.assignments, self.communiques, self.absences]

    def _run(self, ds: Dataset, fetch) -> None:
        """Refresh one dataset; on failure keep the old copy and record the error.
        SessionExpired is re-raised so the scheduler can back off."""
        ds.last_attempt = time.time()
        try:
            ds.data, ds.updated, ds.error = fetch(), time.time(), None
        except Exception as e:  # noqa: BLE001 - one page failing must not stop the others
            ds.error = describe(e)
            log.warning("Refresh %s failed: %s", ds.name, ds.error)
            if isinstance(e, SessionExpired):
                raise

    # ----- refreshers -----
    def refresh_mio(self) -> None:
        self._run(self.mio, lambda: parse_mio_list(self.c.get(self.s.mio_list_path).text))

    def refresh_events(self) -> None:
        self._run(self.events, lambda: parse_events(self.c.get(self.s.events_path).text, self.s.base_url))

    def refresh_grades(self) -> None:
        self._run(self.grades, self._fetch_grades)

    def _fetch_grades(self) -> list[dict]:
        lea = self.c.get(self.s.lea_path)
        summary = self.c.get(urljoin(lea.url, find_link(lea.text, self.s.labels.grades_link)))
        out = []
        for course in parse_grades_summary(summary.text, self.s.labels):
            href = course.pop("_detail_href")
            key = course["course_code"]
            sig = (course["current_mark"], course["current_percent"],
                   course["class_average_percent"], course["status"])
            old = self._course_cache.get(key)
            detail = None
            if course["status"] != "no_grades":
                if old and old["sig"] == sig and time.time() - old["at"] < COURSE_DETAIL_MAX_AGE:
                    detail = old["detail"]
                else:
                    detail = parse_course_grades(self.c.get(urljoin(summary.url, href)).text, self.s.labels)
                    self._course_cache[key] = {"sig": sig, "at": time.time(), "detail": detail}
            out.append({
                **course,
                "final_mark": detail.get("final_mark") if detail else None,
                "class_median_percent": detail.get("class_median_percent") if detail else None,
                "categories": detail["categories"] if detail else [],
                "evaluations": detail["evaluations"] if detail else [],
            })
        return out

    # ----- Léa documents -----
    def refresh_documents(self) -> None:
        self._run(self.documents, self._fetch_documents)

    def _documents_summary(self):
        lea = self.c.get(self.s.lea_path)
        summary = self.c.get(urljoin(lea.url, find_link(lea.text, self.s.labels.documents_link)))
        return summary, parse_documents_summary(summary.text)

    @staticmethod
    def _public(doc: dict) -> dict:
        return {k: v for k, v in doc.items() if not k.startswith("_")}

    def _fetch_documents(self) -> list[dict]:
        summary, courses = self._documents_summary()
        out = []
        for course in courses:
            href = course.pop("_href")
            key = (course["course_code"], course["group"])
            sig = (course["document_count"], tuple(course["latest"]), course["has_new"])
            old = self._docs_cache.get(key)
            if old and old["sig"] == sig and time.time() - old["at"] < COURSE_DETAIL_MAX_AGE:
                docs = old["docs"]
            elif course["document_count"] == 0:
                docs = []
            else:
                docs = [self._public(d) for d in parse_course_documents(self.c.get(urljoin(summary.url, href)).text)]
                self._docs_cache[key] = {"sig": sig, "at": time.time(), "docs": docs}
            out.append({**course, "new_count": sum(d["new"] for d in docs), "documents": docs})
        return out

    def download_document(self, doc_id: str) -> tuple[bytes, str, str]:
        """Download one Léa document: (content, content type, file name)."""
        if not DOC_ID.match(doc_id):
            raise NotFound("Not a Léa document id")
        course = next((c for c in self.documents.get() for d in c["documents"] if d["id"] == doc_id), None)
        if course is None:
            raise NotFound("Document not in your latest Léa documents list")
        doc = next(d for d in course["documents"] if d["id"] == doc_id)
        if doc["kind"] != "file":
            raise NotFound("This item is a video: it can only be watched on Léa")
        if doc["new"] and not self.s.lea_allow_download_new:
            raise NotAllowed("This document is new: downloading it removes its 'new' star on Omnivox. "
                             "Open it on Léa first, or set LEA_ALLOW_DOWNLOAD_NEW=true.")
        # Léa links hold per-session tokens, so walk to the course page again
        summary, courses = self._documents_summary()
        row = next((c for c in courses if (c["course_code"], c["group"]) == (course["course_code"], course["group"])), None)
        if row is None:
            raise NotFound("Course no longer listed in Léa documents")
        listing = self.c.get(urljoin(summary.url, row["_href"]))
        live = next((d for d in parse_course_documents(listing.text) if d["id"] == doc_id), None)
        if live is None or not live["_href"]:
            raise NotFound("Document no longer available on Léa")
        r = self.c.get(urljoin(listing.url, live["_href"]))
        if "text/html" in (r.headers.get("content-type") or ""):
            raise ParseError("Léa returned a web page instead of the file")
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', r.headers.get("content-disposition") or "")
        name = unquote(m.group(1)) if m else (doc["file_name"] or doc_id)
        doc["new"] = False  # Omnivox now counts it as retrieved
        course["new_count"] = sum(d["new"] for d in course["documents"])
        return r.content, r.headers.get("content-type") or "application/octet-stream", name

    # ----- Léa assignments (never opens one: that counts the statement as retrieved) -----
    def refresh_assignments(self) -> None:
        self._run(self.assignments, self._fetch_assignments)

    def _fetch_assignments(self) -> list[dict]:
        lea = self.c.get(self.s.lea_path)
        summary = self.c.get(urljoin(lea.url, find_link(lea.text, self.s.labels.assignments_link)))
        out = []
        for course in parse_assignments_summary(summary.text):
            href = course.pop("_href")
            key = (course["course_code"], course["group"])
            sig = (course["assignment_count"], course["next_due_text"], course["has_unopened"],
                   course["has_new_correction"])
            old = self._assign_cache.get(key)
            if course["assignment_count"] == 0:
                items = []
            elif old and old["sig"] == sig and time.time() - old["at"] < COURSE_DETAIL_MAX_AGE:
                items = old["items"]
            else:
                items = parse_course_assignments(self.c.get(urljoin(summary.url, href)).text)
                self._assign_cache[key] = {"sig": sig, "at": time.time(), "items": items}
            out.append({**course, "assignments": items})
        return out

    # ----- Léa announcements (list from the Léa home page) -----
    def refresh_communiques(self) -> None:
        self._run(self.communiques, self._fetch_communiques)

    def _fetch_communiques(self) -> list[dict]:
        items = parse_communique_list(self.c.get(self.s.lea_path).text)
        return [self._public(i) for i in items]

    def communique(self, cid: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{16}", cid):
            raise NotFound("Not an announcement id")
        if cid in self._communique_bodies:
            return self._communique_bodies[cid]
        known = next((i for i in self.communiques.get() if i["id"] == cid), None)
        if known is None:
            raise NotFound("Announcement not in your latest Léa list")
        lea = self.c.get(self.s.lea_path)  # fresh session links
        live = next((i for i in parse_communique_list(lea.text) if i["id"] == cid), None)
        if live is None or not live["_url"]:
            raise NotFound("Announcement no longer listed on Léa")
        if live["unread"] and not self.s.lea_allow_open_unread_communiques:
            raise NotAllowed("This announcement is unread: opening it marks it read on Omnivox, "
                             "and it can't be made unread again. Read it on Léa first, "
                             "or set LEA_ALLOW_OPEN_UNREAD_COMMUNIQUES=true.")
        body = parse_communique(self.c.get(urljoin(lea.url, live["_url"])).text)
        full = {**self._public(live), **body, "unread": False, "title_truncated": False}
        known["unread"] = False
        if not live["unread"]:
            self._communique_bodies[cid] = full  # announcements don't change once read
        return full

    # ----- Léa absences -----
    def absences_stale(self) -> bool:
        return self.absences.updated is None or time.time() - self.absences.updated > ABSENCES_MAX_AGE

    def refresh_absences(self) -> None:
        self._run(self.absences, self._fetch_absences)

    def _fetch_absences(self) -> dict:
        lea = self.c.get(self.s.lea_path)
        r = self.c.get(urljoin(lea.url, find_link(lea.text, self.s.labels.absences_link)))
        return parse_absences(r.text)

    # ----- Exam schedule -----
    def exams_stale(self) -> bool:
        return self.exams.updated is None or time.time() - self.exams.updated > SCHEDULE_MAX_AGE

    def refresh_exams(self) -> None:
        self._run(self.exams, self._fetch_exams)

    def _fetch_exams(self) -> list[dict]:
        picker = self._follow_js(self.c.get(self.s.exams_path))
        action, sessions = parse_session_picker(picker.text)
        action = urljoin(picker.url, action)
        confirm = re.search(r'name="Confirm"[^>]*value="([^"]*)"|value="([^"]*)"[^>]*name="Confirm"', picker.text)
        confirm_value = next((g for g in (confirm.groups() if confirm else ()) if g), "")
        current = next((i for i, x in enumerate(sessions) if x["selected"]), len(sessions) - 1)
        out = []
        for sess in sessions[current:]:  # the current semester and any later one
            page = self._follow_js(self.c.post_form(action, {"AnSession": sess["code"], "Confirm": confirm_value}))
            exams = parse_exams(page.text)
            out.append({"code": sess["code"], "name": sess["name"], "current": sess["selected"],
                        "available": bool(exams), "message": None if exams else unavailable_notice(page.text),
                        "exams": exams})
        return out

    # ----- Cancelled classes -----
    def refresh_cancellations(self) -> None:
        self._run(self.cancellations, self._fetch_cancellations)

    def _fetch_cancellations(self) -> list[dict]:
        r = self.c.get(self.s.cancellations_path)
        if "CoursAnnuleDefault" not in r.text:  # direct load didn't work: go through the portal link
            log.info("Cancelled classes: direct page didn't load, using the portal link")
            r = self._follow_js(self.c.get(self.s.cancellations_entry_path))
        items = parse_cancellations(r.text)
        # also count as "mine" anything matching a course in my current schedule
        mine = {(c["course_code"], c["group"]) for sess in (self.schedule.data or []) for c in sess["courses"]
                if c["course_code"]}
        codes = {code for code, _ in mine}
        for it in items:
            if not it["is_mine"] and it["course_code"] in codes:
                it["is_mine"] = it["group"] is None or (it["course_code"], it["group"]) in mine
        return items

    # ----- Class schedule -----
    def schedule_stale(self) -> bool:
        return self.schedule.updated is None or time.time() - self.schedule.updated > SCHEDULE_MAX_AGE

    def refresh_schedule(self) -> None:
        self._run(self.schedule, self._fetch_schedule)

    def _follow_js(self, r):
        """The student portal redirects with JavaScript; follow it (max 5 hops)."""
        for _ in range(5):
            m = _JS_REDIRECT.search(r.text)
            if not m:
                return r
            r = self.c.get(urljoin(r.url, unquote(m.group(1))))
        return r

    def _fetch_schedule(self) -> list[dict]:
        picker = self._follow_js(self.c.get(self.s.schedule_path))
        action, sessions = parse_session_picker(picker.text)
        action = urljoin(picker.url, action)
        current = next((i for i, x in enumerate(sessions) if x["selected"]), len(sessions) - 1)
        out = []
        for sess in sessions[current:]:  # the current semester and any later one
            entry = {"code": sess["code"], "name": sess["name"], "current": sess["selected"],
                     "available": False, "message": None, "courses": [], "week": []}
            view = self._follow_js(self.c.post_form(action, {"AnSession": sess["code"],
                                                             "Confirm": "Consulter mon horaire"}))
            notice = unavailable_notice(view.text)
            if notice:
                entry["message"] = notice
                out.append(entry)
                continue
            printable = self.c.get(urljoin(view.url, find_printable_link(view.text)))
            form_action, data = printable_form(printable.text)
            short = self._follow_js(self.c.post_form(urljoin(printable.url, form_action), data))
            entry.update(available=True, **parse_short_schedule(short.text, sess["code"]))
            out.append(entry)
        return out

    # ----- MIO message (on demand, read messages only, cached) -----
    def mio_message(self, msg_id: str) -> dict:
        if not MESSAGE_ID.match(msg_id):
            raise NotFound("Not a MIO message id")
        if msg_id in self._bodies:
            return self._bodies[msg_id]
        summary = next((m for m in self.mio.get() if m["id"] == msg_id), None)
        if summary is None:
            raise NotFound("Message not in your latest MIO list")
        was_unread = summary["unread"]
        if was_unread and not self.s.mio_allow_open_unread:
            raise UnreadMessageRefused(
                "This message is unread; opening it marks it read on Omnivox. "
                "Read it on Omnivox first, or set MIO_ALLOW_OPEN_UNREAD=true."
            )
        html = self.c.get(self.s.mio_message_path.format(id=msg_id)).text
        msg = {"id": msg_id, **parse_mio_message(html), "attachments_on_omnivox": summary["has_attachment"]}
        if was_unread:
            msg["shown_as_unread_again"] = self._restore_unread(msg_id) if self.s.mio_restore_unread else False
            summary["unread"] = msg["shown_as_unread_again"]
            summary["marked_to_reread"] = msg["shown_as_unread_again"]
        self._bodies[msg_id] = msg
        return msg

    def _list_row(self, msg_id: str) -> dict | None:
        rows = parse_mio_list(self.c.get(self.s.mio_list_path).text)
        self.mio.data, self.mio.updated = rows, time.time()
        return next((m for m in rows if m["id"] == msg_id), None)

    def _restore_unread(self, msg_id: str) -> bool:
        """After opening an unread message, make Omnivox show it as unread again
        by turning on its "À relire" marker. The marker is a toggle, so check the
        state first and confirm it afterwards. Returns True if it shows as unread."""
        try:
            row = self._list_row(msg_id)
            if row is None:
                return False
            if row["unread"]:          # still shown as unread (nothing to do)
                return True
            r = self.c.post_form(self.s.mio_reread_path,
                                 {"oidMessage": msg_id[:36], "mioEnvoi": "false"})
            log.info("Set 'À relire' on an opened message (answer: %s)", "true" if "true" in r.text.lower() else "?")
            row = self._list_row(msg_id)
            return bool(row and row["unread"])
        except Exception as e:  # noqa: BLE001 - the message itself was read fine
            log.warning("Could not mark message as unread again: %s", describe(e))
            return False
