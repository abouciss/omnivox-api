"""Unofficial, read-only Omnivox API. Run: python main.py"""
from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Response, Security
from fastapi.security import APIKeyHeader

from omnivox.client import OmnivoxClient
from omnivox.config import load_settings
from omnivox.data import NotAllowed, NotFound, NotReady, Store, UnreadMessageRefused, describe
from omnivox.scheduler import Scheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
settings = load_settings()
if len(settings.api_key) < 16:
    raise SystemExit("Set API_KEY in .env (16+ characters). See .env.example.")

client = OmnivoxClient(settings)
store = Store(client, settings)
scheduler = Scheduler(client, store)


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler.start()  # first refresh starts right away, in the background
    yield
    scheduler.stop()


app = FastAPI(title="Omnivox API (unofficial, read-only)", lifespan=lifespan)
_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_key(key: str | None = Security(_key_header)) -> None:
    if not key or not secrets.compare_digest(key, settings.api_key):
        raise HTTPException(status_code=401, detail="Missing or wrong X-API-Key header")


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


@app.get("/health", dependencies=[Depends(require_key)])
def health():
    return {
        "logged_in": client.logged_in,
        "last_refresh": _iso(scheduler.last_refresh),
        "next_refresh": _iso(scheduler.next_refresh) if not scheduler.paused_until else None,
        "last_keepalive": _iso(scheduler.last_keepalive),
        "last_successful_request": _iso(client.last_ok),
        "paused_until": _iso(scheduler.paused_until),
        "error": client.last_error,
        "two_factor_mode": settings.two_factor,
        "data": {
            ds.name: {"updated_at": _iso(ds.updated), "error": ds.error, "loaded": ds.data is not None}
            for ds in store.datasets()
        },
    }


def _stored(ds):
    """Stored copy of a dataset, or a clear 503 if nothing is loaded yet."""
    try:
        return ds.get()
    except NotReady as e:
        raise HTTPException(503, detail=str(e))


def _meta(ds) -> dict:
    # stale data is still served; "error" says why it couldn't be refreshed
    return {"updated_at": _iso(ds.updated), "error": ds.error}


DEFAULT_EVENT_CATEGORIES = "LEA,EXAMEN,COURS,CALSCOLAIRE,RENDEZVOUS"


@app.get("/events", dependencies=[Depends(require_key)])
def events(
    days: int = 60,
    categories: str = DEFAULT_EVENT_CATEGORIES,
    include_past: bool = False,
):
    """Upcoming events. categories: comma list of LEA, EXAMEN, COURS,
    CALSCOLAIRE, RENDEZVOUS, COMMUNAUTE, or ALL."""
    from datetime import date, timedelta

    evs = _stored(store.events)
    wanted = {c.strip().upper() for c in categories.split(",") if c.strip()}
    today = date.today().isoformat()
    until = (date.today() + timedelta(days=days)).isoformat()
    out = [
        e for e in evs
        if ("ALL" in wanted or e["category"] in wanted)
        and e["date"] <= until
        and (include_past or ((e["end_date"] or e["date"]) >= today and not e["past"]))
    ]
    return {**_meta(store.events), "count": len(out), "events": out}


@app.get("/grades", dependencies=[Depends(require_key)])
def grades(course: str | None = None, summary_only: bool = False):
    """Grades per course. course: filter by course code or part of its name."""
    data = _stored(store.grades)
    if course:
        q = course.lower()
        data = [c for c in data if q in (c["course_code"] or "").lower() or q in c["course"].lower()]
    if summary_only:
        data = [{k: v for k, v in c.items() if k not in ("categories", "evaluations")} for c in data]
    return {**_meta(store.grades), "count": len(data), "courses": data}


@app.get("/documents", dependencies=[Depends(require_key)])
def documents(course: str | None = None, new_only: bool = False, summary_only: bool = False):
    """Léa documents per course. course: code or part of the name.
    new_only: only documents you haven't downloaded yet."""
    data = _stored(store.documents)
    if course:
        q = course.lower()
        data = [c for c in data if q in (c["course_code"] or "").lower() or q in c["course"].lower()]
    if new_only:
        data = [{**c, "documents": [d for d in c["documents"] if d["new"]]} for c in data]
        data = [c for c in data if c["documents"]]
    if summary_only:
        data = [{k: v for k, v in c.items() if k != "documents"} for c in data]
    return {**_meta(store.documents), "count": len(data), "courses": data}


@app.get("/documents/{doc_id}/download", dependencies=[Depends(require_key)])
def document_download(doc_id: str):
    """Download a Léa document (fetched from Omnivox when you ask)."""
    from urllib.parse import quote

    try:
        content, ctype, name = store.download_document(doc_id)
    except NotFound as e:
        raise HTTPException(404, detail=str(e))
    except NotAllowed as e:
        raise HTTPException(409, detail=str(e))
    except NotReady as e:
        raise HTTPException(503, detail=str(e))
    except Exception as e:  # session expired, page changed, network
        raise HTTPException(502, detail=describe(e))
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "")
    return Response(content, media_type=ctype, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


def _course_match(c: dict, q: str) -> bool:
    q = q.lower()
    return q in (c.get("course_code") or "").lower() or q in (c.get("course") or "").lower()


@app.get("/assignments", dependencies=[Depends(require_key)])
def assignments(course: str | None = None, pending_only: bool = False, upcoming_only: bool = False):
    """Léa assignments per course. pending_only: not submitted yet.
    upcoming_only: due date still ahead."""
    data = _stored(store.assignments)
    if course:
        data = [c for c in data if _course_match(c, course)]
    now = datetime.now().strftime("%Y-%m-%dT%H:%M")
    def keep(a):
        if pending_only and a["submitted"]:
            return False
        return not upcoming_only or (a["due"] is not None and a["due"] >= now[:len(a["due"])])
    if pending_only or upcoming_only:
        data = [{**c, "assignments": [a for a in c["assignments"] if keep(a)]} for c in data]
        data = [c for c in data if c["assignments"]]
    return {**_meta(store.assignments), "count": len(data), "courses": data}


@app.get("/communiques", dependencies=[Depends(require_key)])
def communiques(course: str | None = None, unread_only: bool = False):
    """Léa announcements (newest per course first)."""
    data = _stored(store.communiques)
    if course:
        data = [c for c in data if _course_match(c, course)]
    if unread_only:
        data = [c for c in data if c["unread"]]
    return {**_meta(store.communiques), "count": len(data), "communiques": data}


@app.get("/communiques/{cid}", dependencies=[Depends(require_key)])
def communique(cid: str):
    try:
        return store.communique(cid)
    except NotFound as e:
        raise HTTPException(404, detail=str(e))
    except NotAllowed as e:
        raise HTTPException(409, detail=str(e))
    except NotReady as e:
        raise HTTPException(503, detail=str(e))
    except Exception as e:
        raise HTTPException(502, detail=describe(e))


@app.get("/absences", dependencies=[Depends(require_key)])
def absences(course: str | None = None):
    """Léa absences for the current semester, per course (hours)."""
    data = _stored(store.absences)
    courses = [c for c in data["courses"] if not course or _course_match(c, course)]
    return {**_meta(store.absences), "session": data["session"],
            "total_hours": round(sum(c["total_hours"] for c in courses), 2), "courses": courses}


@app.get("/exams", dependencies=[Depends(require_key)])
def exams(session: str = "all", upcoming_only: bool = False):
    """Exam schedule. session: all (current + later), current, next or a code
    like 20271. upcoming_only: drop exams before today."""
    from datetime import date

    sessions = _stored(store.exams)
    if session == "current":
        sessions = [x for x in sessions if x["current"]]
    elif session == "next":
        sessions = [x for x in sessions if not x["current"]][:1]
    elif session != "all":
        sessions = [x for x in sessions if x["code"] == session]
    if upcoming_only:
        today = date.today().isoformat()
        sessions = [{**x, "exams": [e for e in x["exams"] if (e["date"] or "9999") >= today]} for x in sessions]
    return {**_meta(store.exams), "count": len(sessions), "sessions": sessions}


@app.get("/cancellations", dependencies=[Depends(require_key)])
def cancellations(mine_only: bool = True, include_past: bool = False):
    """Cancelled classes from Omnivox's "Cours annulés" page. mine_only: only
    your courses (default). include_past: keep ones dated before today."""
    from datetime import date

    items = _stored(store.cancellations)
    today = date.today().isoformat()
    out = [c for c in items
           if (not mine_only or c["is_mine"])
           and (include_past or c["date"] is None or c["date"] >= today)]
    return {**_meta(store.cancellations), "count": len(out), "cancellations": out}


@app.get("/schedule", dependencies=[Depends(require_key)])
def schedule(session: str = "all", day: str | None = None):
    """Class schedule. session: all (current + later), current, next, or a code
    like 20271. day: monday..sunday or today, to get only that day's classes."""
    from datetime import date

    sessions = _stored(store.schedule)
    if session == "current":
        sessions = [x for x in sessions if x["current"]]
    elif session == "next":
        sessions = [x for x in sessions if not x["current"]][:1]
    elif session != "all":
        sessions = [x for x in sessions if x["code"] == session]
    if day:
        wanted, today = day.lower(), date.today().isoformat()
        only_running = wanted == "today"  # today: only courses running today
        if only_running:
            wanted = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][date.today().weekday()]
        sessions = [{**x, "week": [
            m for m in x["week"] if m["day"] == wanted and (
                not only_running or ((m["start_date"] or "") <= today <= (m["end_date"] or "9999")))
        ]} for x in sessions]
        if only_running:  # mark today's classes that Omnivox lists as cancelled
            cancelled = [c for c in (store.cancellations.data or []) if c["is_mine"] and c["date"] == today]
            for x in sessions:
                x["week"] = [{**m, "cancelled": next(
                    (c for c in cancelled if c["course_code"] == m["course_code"]
                     and (c["start_time"] is None or c["start_time"] == m["start"])), None)}
                    for m in x["week"]]
    return {**_meta(store.schedule), "count": len(sessions), "sessions": sessions}


@app.get("/mio", dependencies=[Depends(require_key)])
def mio(limit: int = 50, unread_only: bool = False):
    msgs = _stored(store.mio)
    if unread_only:
        msgs = [m for m in msgs if m["unread"]]
    return {**_meta(store.mio), "count": len(msgs[:limit]), "messages": msgs[:limit]}


@app.get("/mio/{msg_id}", dependencies=[Depends(require_key)])
def mio_message(msg_id: str):
    try:
        return store.mio_message(msg_id)
    except NotFound as e:
        raise HTTPException(404, detail=str(e))
    except UnreadMessageRefused as e:
        raise HTTPException(409, detail=str(e))
    except NotReady as e:
        raise HTTPException(503, detail=str(e))
    except Exception as e:  # session expired, page changed, network
        raise HTTPException(502, detail=describe(e))


if __name__ == "__main__":
    # Always localhost only.
    uvicorn.run(app, host="127.0.0.1", port=settings.port)
