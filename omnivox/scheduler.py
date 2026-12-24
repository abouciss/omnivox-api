"""Background refresh (every ~10 min) and keep-alive (every ~7 min).

- Runs in one daemon thread; all Omnivox requests still go through the
  client's lock and random delay, so nothing ever runs in parallel.
- Keep-alive loads the home page only if nothing else touched Omnivox recently.
- If the session is expired and can't be renewed, refreshes pause with a
  growing back-off (30 min, then up to 4 h) so we don't keep retrying logins.
  Running `python login.py` (which rewrites session.json) resumes at once.
"""
from __future__ import annotations

import logging
import random
import threading
import time

from .client import OmnivoxClient, SessionExpired
from .data import Store

log = logging.getLogger("omnivox.scheduler")

REFRESH_EVERY = 10 * 60
KEEPALIVE_EVERY = 7 * 60
JITTER = 45                    # +/- seconds, so requests don't look clockwork
BACKOFF_START, BACKOFF_MAX = 30 * 60, 4 * 3600


class Scheduler:
    def __init__(self, client: OmnivoxClient, store: Store):
        self.c, self.store = client, store
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="omnivox-refresh", daemon=True)
        self.last_refresh: float | None = None       # last full refresh cycle finished
        self.next_refresh: float = time.time()        # first cycle right away
        self.last_keepalive: float | None = None
        self.paused_until: float | None = None
        self._backoff = BACKOFF_START
        self._session_mtime_at_pause: float | None = None

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @staticmethod
    def _jitter(seconds: float) -> float:
        return seconds + random.uniform(-JITTER, JITTER)

    def _session_mtime(self) -> float:
        try:
            return self.c.s.session_file.stat().st_mtime
        except FileNotFoundError:
            return 0.0

    def _pause(self, reason: Exception) -> None:
        self.paused_until = time.time() + self._backoff
        self._session_mtime_at_pause = self._session_mtime()
        log.warning("Session problem (%s); pausing refreshes for %d min", reason, self._backoff // 60)
        self._backoff = min(self._backoff * 2, BACKOFF_MAX)

    def _refresh_all(self) -> None:
        log.info("Refreshing MIO, events, grades, documents, assignments, announcements, cancellations")
        try:
            # events first: it loads the home page, which also keeps the session alive
            jobs = [self.store.refresh_events, self.store.refresh_mio, self.store.refresh_grades,
                    self.store.refresh_documents, self.store.refresh_assignments,
                    self.store.refresh_communiques]
            if self.store.absences_stale():  # absences: every ~1 h
                jobs.append(self.store.refresh_absences)
            if self.store.schedule_stale():  # class schedule: every ~6 h only
                jobs.append(self.store.refresh_schedule)
            if self.store.exams_stale():     # exam schedule: every ~6 h only
                jobs.append(self.store.refresh_exams)
            jobs.append(self.store.refresh_cancellations)  # after the schedule (used to spot mine)
            for refresh in jobs:
                if self._stop.is_set():
                    return
                refresh()
        except SessionExpired as e:
            self._pause(e)
            return
        self.paused_until, self._backoff = None, BACKOFF_START
        self.last_refresh = time.time()
        log.info("Refresh done")

    def _keepalive(self) -> None:
        try:
            self.c.get(self.c.s.home_path)
            self.last_keepalive = time.time()
            log.info("Keep-alive OK")
        except SessionExpired as e:
            self._pause(e)
        except Exception as e:  # network hiccup: try again next time
            log.warning("Keep-alive failed: %s", e.__class__.__name__)

    def _loop(self) -> None:
        while not self._stop.wait(1 if self.last_refresh is None and not self.paused_until else 5):
            now = time.time()
            if self.paused_until:
                if self._session_mtime() != self._session_mtime_at_pause:
                    log.info("session.json changed; reloading it and resuming")
                    self.c.reload_session_file()
                    self.paused_until, self._backoff = None, BACKOFF_START
                    self.next_refresh = now
                elif now < self.paused_until:
                    continue
                else:
                    self.next_refresh = now  # back-off over: try again
            if now >= self.next_refresh:
                self._refresh_all()
                self.next_refresh = time.time() + self._jitter(REFRESH_EVERY)
            elif now - self.c.last_request_at >= KEEPALIVE_EVERY and not self.paused_until:
                self._keepalive()
