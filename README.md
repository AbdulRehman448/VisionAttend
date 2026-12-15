# Attendance System Using Face Recognition

A Flask web app that takes classroom attendance from a browser webcam. You start one session
— there is no class or subject to pick — and anyone recognized is marked present for the day
under their own class, after passing a randomly assigned liveness challenge. Admins get a
dashboard with today's numbers, per-student attendance rates, day-by-day history, and trends.

## How attendance works

**Only presence is stored.** A check-in row records that a student was seen on a date.
Absence is *derived* at report time: a student is absent for a day if their class has
check-ins that day and they have none. This has some useful consequences:

- Nothing is selected when a session starts, and no roster is held open.
- There is no "save" step that can be forgotten — each check-in is committed as it happens,
  so closing the tab or crashing loses nothing.
- Several sessions can run in the same day without overwriting each other.
- A day where a class held no session doesn't count against anyone's attendance rate.

## Features

- **Browser-based capture** — the page grabs frames from the webcam and posts them to the
  server; no desktop OpenCV window is involved.
- **1:N face matching** — a live frame is compared against every registered student, so a
  match resolves to one specific student, who is then filed under their own class.
- **Randomized liveness challenge** — each student is asked at random to blink, smile, or
  turn their head. The challenge isn't known in advance, so a held-up photo won't pass.
- **Frame quality gates** — frames that are too blurry, too dark, or at too sharp an angle
  are rejected before recognition runs, with a specific message telling the user what to fix.
- **Admin dashboard** — today at a glance per class, recent check-ins, attendance rate per
  student, day-by-day history with drill-down, a trend chart, and CSV/XLSX export.
- **Accounts and roles** — login required throughout. Teachers can run sessions; the
  dashboard, records browser, and student management are Admin-only.
- **Optional geofencing** — attendance can be restricted to devices physically near the school.
- **Encrypted biometrics** — face vectors are Fernet-encrypted at rest, never stored as
  pickled objects, and uploaded photos are processed in memory and never written to disk.
- **Login throttling** — repeated failures from the same user and IP are locked out.

## Tech Stack

Flask · Flask-Login · Flask-SQLAlchemy · Flask-WTF (CSRF) · OpenCV · face_recognition / dlib
· NumPy · Matplotlib · openpyxl · cryptography

## Project Structure

```text
Attendance-System-Using-Face-Recognization/
├── app.py                  # Flask app: routes, face pipeline, liveness, dashboard
├── models.py               # User / Batch / Student / AttendanceRecord models
├── init_db.py              # Creates tables and seeds default batches + admin user
├── register_students.py    # Bulk-register students from a Photos/ folder
├── requirements.txt
├── .env.example            # Copy to .env and fill in
├── attendance.db           # SQLite database, source of truth (gitignored)
├── static/
│   ├── attendance/         # Human-readable CSV mirror of each class-day
│   ├── generated_analytics/# Generated chart images (gitignored, auto-pruned)
│   └── css/style.css
└── templates/
```

## Prerequisites

- Python 3.10+ (tested on 3.12)
- A webcam on the machine running the browser
- A C++ toolchain and CMake for building `dlib`

## Setup

**1. Create and activate a virtual environment**

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

**2. Install dependencies**

```bash
pip install -r requirements.txt
```

This pulls `face_recognition_models` from GitHub (it isn't on PyPI) and `setuptools`, which
that package needs for `pkg_resources`. Without both, every face operation fails — see
Troubleshooting.

**3. Configure secrets**

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"                      # SECRET_KEY
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # FACE_VECTOR_ENCRYPTION_KEY
```

Paste both into `.env`. **Set these before registering any students.** If they are unset the
app generates throwaway keys at startup and warns you — logins won't survive a restart, and
face data registered under a throwaway key becomes permanently unreadable.

**4. Initialize the database**

```bash
python init_db.py
```

Creates the tables, seeds `BatchA` / `BatchB`, and creates an `admin` user with the password
from `ADMIN_DEFAULT_PASSWORD` (default `admin123`). Change it from the UI after first login.

**5. Register students** — either bulk-import from a folder:

```bash
python register_students.py --photos-dir Photos --batch BatchA
```

Images placed directly in `Photos/` use `--batch`; images in subfolders take the subfolder
name as the batch. Each file must contain exactly one face, and the filename (without
extension) becomes the student's name.

Or add them one at a time from the web UI under **Students** (admin only).

**6. Run**

```bash
python app.py
```

Open <http://127.0.0.1:5000> and sign in.

## Environment Variables

All are read from `.env` (or the real environment, which takes precedence).

| Variable | Required | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | Yes | Signs session cookies. Changing it logs everyone out. |
| `FACE_VECTOR_ENCRYPTION_KEY` | Yes | Fernet key encrypting face vectors at rest. Losing it means re-registering every student. |
| `ADMIN_DEFAULT_PASSWORD` | No | Password for the seeded `admin` user. Only applies at first database creation. |
| `SCHOOL_LATITUDE` / `SCHOOL_LONGITUDE` | No | Set both to enable geofencing. |
| `GEOFENCE_RADIUS_METERS` | No | Allowed distance from the school, default `150`. |
| `FLASK_DEBUG` | No | `1` enables the Werkzeug debugger. Localhost only — it is a remote code execution console. |

## Usage

1. Sign in, then click **Take Attendance** and **Start Session**.
2. Allow camera access (and location, if geofencing is on). The page starts sending frames.
3. Each recognized student is prompted with their own challenge — *blink*, *smile*, or
   *turn your head*. On success they're marked present for today under their own class, and
   appear in the live check-in list.
4. Click **End Session** when you're done. This only closes the camera; every check-in was
   already saved.
5. Admins can review everything on the **Dashboard**.

Camera and geolocation access require a secure context: browsers only permit them on
`https://` or on `localhost`. Reaching the app over a LAN IP will silently block both.

## Dashboard

At `/attendance_report`, admin only:

- **Today at a glance** — present/total and rate per class, plus recent check-ins.
- **Range filter** — pick a date range and optionally one class; everything below follows it.
- **Trend** — attendance rate over time, one line per class.
- **Attendance by student** — days present, days absent, and rate, worst first. The
  denominator is the number of days that student's class actually held a session in the
  range, so holidays and no-class days don't drag anyone down.
- **Day by day** — one row per class-day, with a drill-down to the full present/absent roster.
- **Export** — CSV or XLSX of the check-ins in the current range.

`/attendance_archive` lists every attendance CSV on disk for browsing and download.

## Attendance File Location

The database is the source of truth. Alongside it, a human-readable CSV is written per
class-day and rewritten on each check-in, so it always matches the database:

```text
static/attendance/<Batch>/<Month>/<YYYY-MM-DD>.csv
```

Files written by earlier versions used `<Subject>_<YYYY-MM-DD>.csv`. Those are left alone
and stay viewable and downloadable from the records browser.

## Configuration in `app.py`

Classes are defined by `BATCHES` near the top of `app.py`. Liveness and quality thresholds
(`FACE_MATCH_TOLERANCE`, `BLINK_THRESHOLD`, `SMILE_RATIO_THRESHOLD`, `TURN_RATIO_THRESHOLD`,
`BLUR_VARIANCE_THRESHOLD`, `DARKNESS_THRESHOLD`, `POSE_RATIO_THRESHOLD`) are documented
inline and may need tuning for your camera. Login throttling is `LOGIN_MAX_ATTEMPTS` and
`LOGIN_LOCKOUT_SECONDS`.

## Deployment Notes

This is built for a single-process kiosk-style deployment. Live attendance sessions and the
login throttle are held in process memory, so running multiple workers will break both — put
the app behind a single worker, or move that state to Redis first. Always serve over HTTPS:
without it browsers block the camera outright.

## Troubleshooting

**`Please install face_recognition_models with this command...`**
Either the package is missing or `pkg_resources` is unavailable. Both are covered by
`requirements.txt`; verify with:

```bash
python -c "import face_recognition; print('ok')"
```

If it still fails on `No module named 'pkg_resources'`, install `setuptools<81` — newer
versions removed the module that `face_recognition_models` imports.

**`dlib` fails to build**
Install CMake and a C++ compiler, then reinstall in a clean virtual environment.

**"No usable face data is registered"**
The stored encodings can't be decrypted with the current `FACE_VECTOR_ENCRYPTION_KEY`.
Restore the original key, or delete and re-register the affected students.

**Camera or location permission never prompts**
The page isn't in a secure context. Use `localhost` or set up HTTPS.

**No face recognized**
Check lighting and framing — the status line reports the specific quality problem. If a
student is consistently missed, re-upload a clearer photo from the Students page.

**Dashboard is empty**
Nothing has been recorded in the selected range. Widen the dates, or run a session — the
dashboard reads check-ins from the database, not the legacy CSVs. Old subject-based files
are under **Records**.
