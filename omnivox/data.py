"""Fetch + parse into an in-memory store.

Only the background scheduler calls refresh_*(); API endpoints read the stored
copy and never contact Omnivox (except /mio/{id} the first time a given
already-read message is opened; its body is then kept).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

import requests

from .client import OmnivoxClient, SessionExpired
from .config import Settings
from .parsers import ParseError
from .parsers.events import parse_events
from .parsers.grades import find_link, parse_course_grades, parse_grades_summary
from .parsers.mio import MESSAGE_ID, parse_mio_list, parse_mio_message

log = logging.getLogger("omnivox.data")

COURSE_DETAIL_MAX_AGE = 6 * 3600  # re-read unchanged course pages this often


class UnreadMessageRefused(Exception):
    pass


class NotFound(Exception):
    pass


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
        self._bodies: dict[str, dict] = {}   # message id -> parsed message
        self._course_cache: dict[str, dict] = {}

    def datasets(self) -> list[Dataset]:
        return [self.mio, self.events, self.grades]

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
