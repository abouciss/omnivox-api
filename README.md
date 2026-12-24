# omnivox-api (unofficial, read-only by design)

A small self-hosted FastAPI server that logs into **your own** Omnivox account
and returns Léa grades/events and MIO messages as JSON.

> **Unofficial. Use at your own risk.** Not affiliated with Skytech/Omnivox or
> any college. It only reads pages you can already see; it never sends, deletes
> or replies to MIO messages. The one thing it can change: if you allow opening
> unread messages, it puts their "À relire" marker back on (see MIO below).
> Each person runs their own copy with their
> own login. Automated access may be against your college's rules: check first.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env      # then edit .env
```

In `.env` set `OMNIVOX_URL`, `API_KEY` and `TWO_FACTOR`. If `TWO_FACTOR=false`
also set `OMNIVOX_STUDENT_ID` and `OMNIVOX_PASSWORD`.

## First login

- **2-step verification on** (`TWO_FACTOR=true`): `python login.py`
  A browser opens; log in, enter the code, tick "remember this device".
  Cookies are saved to `session.json` (git-ignored, mode 600).
- **2-step only on new devices** (common: a code is only asked on unknown devices): run `python login.py` once and tick "remember this device", then set `TWO_FACTOR=false` so the server can log back in by itself.
- **2-step off** (`TWO_FACTOR=false`): `python login.py --auto` (optional; the
  server also logs in by itself when needed).

Check a saved session at any time: `python login.py --check`

## Run

```bash
python main.py            # listens on http://127.0.0.1:8000 only
```

On startup the server loads MIO, events and grades in the background (about 40 s).
Until then the endpoints answer `503 ... first refresh still running`.

### Run in the background (Linux, systemd user service)

Save as `~/.config/systemd/user/omnivox-api.service` (adjust the path):

```ini
[Unit]
Description=Omnivox API (unofficial, read-only, localhost only)
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=%h/Projects/omnivox-api
ExecStart=%h/Projects/omnivox-api/.venv/bin/python main.py
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=30
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now omnivox-api     # start now and at every login
systemctl --user status omnivox-api
journalctl --user -u omnivox-api -f           # logs
systemctl --user restart omnivox-api          # after editing .env or the code
systemctl --user disable --now omnivox-api    # stop and remove from startup
```

## How it talks to Omnivox

- **Background refresh every ~10 min** (with a little randomness): MIO list,
  the home-page calendar and Léa grades. Endpoints only return the stored copy,
  instantly. If a refresh fails, the last good copy is still served and the
  response's `"error"` field says why.
- **Keep-alive**: if nothing touched Omnivox for 7 min, it loads the home page.
- **One request at a time**, with a random 1.5–4 s pause between requests.
- Grades: a course page is only re-read when its summary changes, or every 6 h.
- Class and exam schedules: refreshed every 6 h (about 10 and 5 requests).
- Léa assignments: 2 requests per refresh, plus a course's list when its
  summary changes (or every 6 h). Announcements: 1 request. Absences: 2
  requests every hour.
- Léa documents: 2 requests per refresh; a course's list is only re-read when
  its summary changes (or every 6 h). The first refresh after a start reads
  every course, so it takes a few minutes. Its pages use two
  forms that only choose what to show (semester, short printable format);
  they are sent as POST like in the browser and change nothing.
- `/mio/{id}` is the only call that may contact Omnivox: the first time an
  (already read) message is opened. Its body is then kept in memory.
- **Session expired**: with `TWO_FACTOR=false` it logs back in by itself
  (re-using the "remembered device"). If that fails, refreshes pause (30 min,
  growing to 4 h) instead of retrying logins; run `python login.py` and it
  resumes within seconds, no restart needed. `/health` shows the state.

## Example calls

```bash
curl -H "X-API-Key: $API_KEY" http://127.0.0.1:8000/health   # login state, last/next refresh, errors
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/mio?limit=10"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/mio?unread_only=true"
curl -H "X-API-Key: $API_KEY" http://127.0.0.1:8000/mio/MESSAGE_ID

# Upcoming events (default: next 60 days, without "Communauté" posts)
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/events"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/events?categories=LEA,EXAMEN&days=120"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/events?categories=ALL&include_past=true"

# Class schedule: current semester + next one once published
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/schedule"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/schedule?session=current&day=monday"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/schedule?day=today"   # only courses running today

# Léa documents per course, and downloading one
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/documents?summary_only=true"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/documents?course=201-SN1&new_only=true"
curl -OJ -H "X-API-Key: $API_KEY" http://127.0.0.1:8000/documents/DOCUMENT_ID/download

# Léa assignments: all, or only those not submitted and still due
curl -H "X-API-Key: $API_KEY" http://127.0.0.1:8000/assignments
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/assignments?pending_only=true&upcoming_only=true"

# Léa announcements (communiqués), and one in full
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/communiques?unread_only=true"
curl -H "X-API-Key: $API_KEY" http://127.0.0.1:8000/communiques/COMMUNIQUE_ID

# Absences this semester (hours per course)
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/absences?course=201-SN3"

# Exam schedule (final exams): current semester + later ones once published
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/exams"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/exams?upcoming_only=true"

# Cancelled classes (yours by default; refreshed every ~10 min)
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/cancellations"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/cancellations?mine_only=false"

# Grades per course, with every evaluation, its class average and comments
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/grades"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/grades?summary_only=true"
curl -H "X-API-Key: $API_KEY" "http://127.0.0.1:8000/grades?course=201-SN3"
```

`/schedule` returns, per semester (`code` like `20263`, `name`, `current`,
`available`, `message` when Omnivox says it isn't published yet): `courses`
(title, code, group, teacher, start/end dates, weekly `meetings` with `day`,
`start`, `end`, `room`, `kind` such as Théorie/Laboratoire) and `week`, every
meeting sorted by day and time. `session`: `all` (default), `current`, `next` or
a code; `day`: `monday`…`sunday` or `today`.

`/documents` returns, per course (`course`, `course_code`, `group`,
`document_count`, `new_count`, `latest`): `documents`, each with `id`,
`category`, `title`, `description`, `available_since`, `kind` (`file` or
`video`), `file_name`, `size` and `new` (not downloaded yet). Filters: `course`,
`new_only`, `summary_only`. `/documents/{id}/download` fetches the file from
Omnivox when you ask (videos can only be watched on Léa). **Downloading a new
document removes its "new" star on Omnivox** (and teachers may see it as
viewed), so new documents are refused with **409** unless you set
`LEA_ALLOW_DOWNLOAD_NEW=true`.

`/assignments` returns, per course (`assignment_count`, `next_due_text`,
`has_unopened`, `has_new_correction`): `assignments`, each with `category`,
`title`, `due` (ISO), `submission_mode` (e.g. "via Léa"), `submitted`,
`submissions` (`submitted_at`, `file_name`), `statement_not_opened` and
`new_correction`. Only the lists are read: the API never opens an assignment
(that counts its statement as retrieved) and never submits anything.

`/communiques` lists Léa announcements from the Léa home page: `id`, `course`,
`course_code`, `group`, `date`, `title` (Léa may cut long ones:
`title_truncated`) and `unread`. `/communiques/{id}` adds `author`,
`published`, `body` and `body_html`. **Opening an unread announcement marks it
read on Omnivox, with no way back**, so unread ones are refused with **409**
unless you set `LEA_ALLOW_OPEN_UNREAD_COMMUNIQUES=true`.

`/absences` returns the semester's absences per course: `total_hours` and
`absences` (`date`, `hours`), plus the overall `total_hours`.

`/exams` returns, per semester (`code`, `name`, `current`, `available`,
`message`): `exams` sorted by date, each with `date`, `start`, `end`, `room`,
`mode` (e.g. in person), `course`, `course_code`, `group`, `teacher`.
`session`: `all` (default), `current`, `next` or a code; `upcoming_only`.

`/cancellations` reads Omnivox's "Cours annulés" page (all cancellations at
the college). Each item: `date`, `start_time`/`end_time`, `room`, `course`,
`course_code`, `group`, `teacher`, `comment`, `posted`, `new`, `is_mine` and the
raw `text`. `is_mine` comes from Omnivox's own marker, or a course code in your
schedule. `/schedule?day=today` adds `cancelled` (the matching item) to each
of today's classes.

Event categories: `LEA` (type `assignment`, `evaluation`, `class_event`),
`EXAMEN`, `COURS`, `CALSCOLAIRE`, `RENDEZVOUS`, `COMMUNAUTE`. Course status in
`/grades`: `in_progress`, `final` (final grade sent) or `no_grades`; an
evaluation not graded yet has `"mark": null`. Each evaluation also has
`comment` (teacher, text), `bonus` (Léa bonus line) and `notes` (any other
line under it).

**Unread MIO messages.** Opening a message marks it read on Omnivox (tested).
By default `/mio/{id}` refuses unread messages with **409**. With
`MIO_ALLOW_OPEN_UNREAD=true` it opens them, and with `MIO_RESTORE_UNREAD=true`
(the default) it then turns on Omnivox's **"À relire"** marker, so the message
shows as unread again in Omnivox (bold, counted in "Réception"). The response
then has `"shown_as_unread_again": true`; the list shows `marked_to_reread`.

Caveats: Omnivox has no real "mark as unread"; "À relire" only makes a read
message look unread. The message still counts as read on Omnivox's side, so
**its sender may see that you read it**. This is the only request the API
sends that changes anything (a POST to `SetEtatIndicateur.asmx`).

Errors: `503` session expired (run `python login.py`), `502` a page changed and
couldn't be parsed (fix the matching file in `omnivox/parsers/`), `504` Omnivox
unreachable.


## Where to fix things when Omnivox changes

Each page is parsed in its own file: `omnivox/parsers/mio.py`,
`omnivox/parsers/events.py` (calendar on the Omnivox home page),
`omnivox/parsers/grades.py` (Léa), `omnivox/parsers/schedule.py` (class
schedule), `omnivox/parsers/exams.py` (exam schedule), `omnivox/parsers/documents.py`
(Léa documents), `assignments.py`, `communiques.py`, `absences.py`,
`omnivox/parsers/cancellations.py` (cancelled classes). Page addresses and link texts are in `.env`
(see `.env.example`).

## Known limitations

- **Barely tested**: one French-language college, one account, Python 3.15 on
  Linux. English page texts are untested guesses. No automated tests.
- **Unread MIO messages**: opening one marks it read. Either the API refuses
  (default), or it opens it and puts the "À relire" marker on so it looks
  unread again, but the sender may still see it as read.
- **MIO**: inbox only, latest 50 messages; attachments are flagged, not
  downloaded.
- **Events** come only from the calendar on the Omnivox home page: if your
  college doesn't show it, `/events` won't work.
- **Grades**: current semester only; evaluation dates are text without a year.
- **Schedule**: read from the "short" printable version (the weekly grid is an
  image). Only regular weekly classes: no one-off changes, cancellations or
  exams (see `/exams`); current and later semesters only.
- **Announcements**: only those shown on the Léa home page are listed (the
  recent ones per course); unread ones can't be opened without marking them
  read. Assignment statements and submitted files can't be downloaded.
- **Documents**: new ones can't be downloaded without removing their star;
  videos aren't downloadable; links to outside sites aren't listed.
- **Exams**: only what Omnivox's "Horaire d'examens" lists (final exams);
  in-class tests and quizzes are in `/events` (Léa).
- **Cancelled classes are untested with real data**: the parser was written
  from the page's stylesheet while the list was empty. Each item keeps its raw
  `text`; if fields come out `null`, fix `omnivox/parsers/cancellations.py`.
- **Re-login needs a "remembered device"**: if Omnivox forgets it (password
  change, cookie expiry), run `python login.py` again.
- **Secrets in plain text**: password in `.env`, cookies in `session.json`
  (readable only by your user, not encrypted).
- **Memory only**: data is lost on restart (about 40 s without data); no
  history and no notifications for new grades or messages.
- **Always refreshing**: ~150 requests/day even when unused. Delays keep it
  gentle, but there's no guarantee Omnivox won't notice.
- **Breaks when Omnivox changes a page**: the endpoint keeps serving the last
  good copy with an error until the matching parser is fixed.

## Other colleges and English-language Omnivox

Only tested at one French-language college so far.
Everything college-specific is in `.env`:

- **Addresses**: `OMNIVOX_URL`, page paths (`OMNIVOX_*_PATH`).
- **Texts the grades parser reads** (`LABEL_*`, see `.env.example`): each
  accepts several alternatives separated by `|`. Defaults contain English
  guesses **and** the French text, so French accounts work as-is; the English
  texts are untested. If `/grades` returns 502 "no link named ..." or a field
  is `null` on an English account, copy the exact text from the Léa page into
  the matching `LABEL_*` setting and restart.
- MIO and events use page structure and codes, not wording, so they should not
  depend on language. `/events` needs the calendar block on the Omnivox home
  page; colleges that don't show it will get a 502 for `/events`.

## Never commit

`.env`, `session.json` and any saved `.html` are in `.gitignore`. Don't add real
pages with your name, grades or messages to the repo.

## License

MIT, see [LICENSE](LICENSE). Provided as is, without warranty; you are
responsible for how you use it with your own account.
