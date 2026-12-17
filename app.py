from flask import Flask, render_template, request, redirect, url_for, flash, abort, jsonify, send_file
from flask_login import LoginManager, current_user, login_user, logout_user, login_required
from flask_wtf import CSRFProtect
from datetime import datetime, date as date_cls, timedelta
from collections import defaultdict
from urllib.parse import urlparse
from cryptography.fernet import Fernet, InvalidToken
from openpyxl import Workbook
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import os
import io
import csv
import re
import base64
import secrets
import time
import random
import math
from functools import wraps
import numpy as np
from dotenv import load_dotenv

from models import db, User, Batch, Student, Subject, ClassSession, AttendanceRecord, SessionDetection
from services import attendance_service, report_service



BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Load secrets from a .env file next to this module, so SECRET_KEY and
# FACE_VECTOR_ENCRYPTION_KEY survive restarts without exporting them by hand every
# session. Real environment variables always win over the file.
load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
_secret_key_env = os.environ.get("SECRET_KEY")
if not _secret_key_env:
    _secret_key_env = secrets.token_urlsafe(32)
    print(
        "WARNING: SECRET_KEY is not set. Generated a temporary key for this process only -- "
        "all login sessions will be invalidated on restart. Add SECRET_KEY to your .env "
        "file (see .env.example) to persist sessions across restarts."
    )
app.secret_key = _secret_key_env
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5MB cap on uploaded student photos

# CSRF protection for all state-changing form POSTs. The JSON /api/* endpoints are exempted
# individually (below) -- they authenticate with an unguessable per-session attendance token
# that an attacker can't forge, which already defeats cross-site request forgery for them.
csrf = CSRFProtect(app)

_face_key_env = os.environ.get("FACE_VECTOR_ENCRYPTION_KEY")
if not _face_key_env:
    _face_key_env = Fernet.generate_key().decode()
    print(
        "WARNING: FACE_VECTOR_ENCRYPTION_KEY is not set. Generated a temporary key for this "
        "process only -- any face data registered now will NOT be readable after a restart. "
        "Add this exact line to your .env file to persist it:\n"
        f"  FACE_VECTOR_ENCRYPTION_KEY={_face_key_env}"
    )
_face_cipher = Fernet(_face_key_env.encode() if isinstance(_face_key_env, str) else _face_key_env)

_geofence_lat_env = os.environ.get("SCHOOL_LATITUDE")
_geofence_lon_env = os.environ.get("SCHOOL_LONGITUDE")
GEOFENCE_ENABLED = _geofence_lat_env is not None and _geofence_lon_env is not None
GEOFENCE_LATITUDE = float(_geofence_lat_env) if GEOFENCE_ENABLED else None
GEOFENCE_LONGITUDE = float(_geofence_lon_env) if GEOFENCE_ENABLED else None
GEOFENCE_RADIUS_METERS = float(os.environ.get("GEOFENCE_RADIUS_METERS", "150"))

app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL") or "sqlite:///" + os.path.join(BASE_DIR, "attendance.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"

# Directories for attendance CSVs and generated charts. Anchored to BASE_DIR rather than
# the process working directory, so the app reads and writes the same files no matter
# where it was launched from.
ATTENDANCE_ROOT = os.path.join(BASE_DIR, 'static', 'attendance')
ANALYTICS_ROOT = os.path.join(BASE_DIR, 'static', 'generated_analytics')
os.makedirs(ATTENDANCE_ROOT, exist_ok=True)
os.makedirs(ANALYTICS_ROOT, exist_ok=True)

# Batches. Attendance is recorded per student per day; a recognized student is filed under
# whichever batch they belong to, so nothing is selected when a session starts.
BATCHES = ['BatchA', 'BatchB']

# Subjects are no longer part of the attendance flow -- kept only so the legacy report
# viewer can still make sense of CSVs written by earlier versions, which were named
# "<Subject>_<date>.csv".
LEGACY_SUBJECTS = ['Math', 'Science', 'English']

MONTHS = {
    1: "January", 2: "February", 3: "March", 4: "April",
    5: "May", 6: "June", 7: "July", 8: "August",
    9: "September", 10: "October", 11: "November", 12: "December"
}

# Simple pattern for safe file-path components (alphanumeric, dash, underscore)
SAFE_NAME_RE = re.compile(r'^[A-Za-z0-9_-]+$')

# In-memory store of live attendance sessions, keyed by an unguessable token.
# Fine for a single-process kiosk deployment; not shared across worker processes.
ACTIVE_SESSIONS = {}
SESSION_TTL_SECONDS = 15 * 60

# Login throttling. Counts recent failures per (username, client IP) so one attacker
# can't grind passwords, while a typo by a real teacher doesn't lock out the whole site.
# In-memory like ACTIVE_SESSIONS -- single-process only; put a real rate limiter in front
# of the app (nginx, flask-limiter with Redis) if you ever run multiple workers.
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 5 * 60
LOGIN_ATTEMPTS = {}
FRAME_INTERVAL_MS = 700

BLINK_THRESHOLD = 0.20
BLINK_FRAMES = 3

# 1:N face match: a live frame's encoding is compared against every registered student's
# encoding (system-wide, not just the current batch); the closest one wins if it's within
# this Euclidean-distance tolerance. Lower = stricter (fewer false matches, more false rejects).
FACE_MATCH_TOLERANCE = 0.55
UNCERTAIN_MATCH_TOLERANCE = 0.65

# Active liveness: each student is assigned one of these challenges at random the
# first time they're seen in a session, so an attacker can't know in advance which
# action a pre-recorded photo/video would need to perform.
#
# Off by default: the challenges proved too slow and finicky in practice, and a student who
# can't get one to register can't mark themselves present at all. With this off, recognition
# alone marks attendance -- which means A PHOTO HELD UP TO THE CAMERA WILL PASS. That is an
# acceptable trade only when a teacher is watching the camera. Set LIVENESS_REQUIRED=1 for
# unsupervised sessions.
LIVENESS_REQUIRED = os.environ.get("LIVENESS_REQUIRED", "").lower() in ("1", "true", "yes")

# Consecutive frames a student must be recognized in before attendance is written. With no
# liveness challenge there is nothing else standing between a single frame and a committed
# database row, so this absorbs the occasional one-frame misidentification. Set to 1 to mark
# on the first sighting.
RECOGNITION_FRAMES = 2

LIVENESS_CHALLENGES = ("blink", "smile", "turn_head")
# Mouth width relative to inter-eye distance (a stable reference that doesn't change with
# expression), not mouth width/height alone -- a neutral closed mouth already has near-zero
# height, so a height-based ratio can't tell "closed" apart from "smiling".
#
# That ratio is compared against the student's OWN neutral face, not a global constant. Its
# absolute value is dominated by face shape rather than expression: a wide-mouthed student
# sits near 0.95 at rest, while a narrow-mouthed one barely reaches 0.95 mid-grin. Any single
# threshold is therefore either unreachable for one of them or always-on for the other. A
# smile widens the mouth by roughly 15-30% over that person's resting width, so a relative
# rise is the part that actually carries the signal.
SMILE_BASELINE_FRAMES = 4     # frames of neutral face sampled before the challenge is issued
SMILE_RISE_FACTOR = 1.10      # ratio must exceed baseline by this much to count as a smile
SMILE_FRAMES = 3              # consecutive above-threshold frames required to count as a smile

# A moderate head turn, using the same eye/nose skew ratio as the pose quality-gate below.
# Deliberately kept under POSE_RATIO_THRESHOLD so a genuine turn still passes the quality
# gate and gets recognized -- turning far enough to trip "bad_angle" just means turn back
# a little. We don't claim a specific left-vs-right direction (see note on _pose_skew_ratio).
TURN_RATIO_THRESHOLD = 1.4
TURN_FRAMES = 3

LIVENESS_VERBS = {
    "blink": ("blink", "blinked"),
    "smile": ("smile", "smiled"),
    "turn_head": ("turn your head slightly to either side", "turned their head"),
}

# Frame-quality gates, checked on the detected face crop before recognition runs.
# These are heuristic thresholds tuned for a typical laptop webcam; adjust if your
# camera runs consistently darker/noisier or the checks feel too strict/lax.
BLUR_VARIANCE_THRESHOLD = 60.0   # variance of Laplacian; lower = blurrier
DARKNESS_THRESHOLD = 60.0        # mean grayscale intensity (0-255); lower = darker
POSE_RATIO_THRESHOLD = 1.8       # left/right eye-to-nose distance skew; higher = sharper angle

QUALITY_MESSAGES = {
    "too_blurry": "Image is too blurry. Hold the camera steady and try again.",
    "too_dark": "Lighting is too dark. Move to a brighter area.",
    "bad_angle": "Face the camera directly (angle is too sharp).",
    "no_face_crop": "Could not get a clear view of your face.",
}


def _check_frame_quality(cv2, frame_bgr, location):
    """Reject a face crop that's too blurry or too dark. Returns a QUALITY_MESSAGES key or None."""
    top, right, bottom, left = location
    crop = frame_bgr[max(top, 0):max(bottom, 0), max(left, 0):max(right, 0)]
    if crop.size == 0:
        return "no_face_crop"

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

    if gray.mean() < DARKNESS_THRESHOLD:
        return "too_dark"

    if cv2.Laplacian(gray, cv2.CV_64F).var() < BLUR_VARIANCE_THRESHOLD:
        return "too_blurry"

    return None


def _pose_skew_ratio(landmarks):
    """How far the nose sits from centered between the eyes: 1.0 = straight-on, higher = more
    turned to one side. Returns None if there isn't enough landmark data to judge.

    Deliberately direction-agnostic (doesn't report *which* side). face_recognition's
    left_eye/right_eye keys follow dlib's convention, and without a real camera to test
    against we can't be confident whether that's the subject's own left/right or the image's
    left/right as seen by the camera -- getting it backwards would mean a "turn left" prompt
    that actually requires turning right. Safer to only claim "turned", not a direction.
    """
    nose_points = landmarks.get("nose_tip") or landmarks.get("nose_bridge")
    left_eye = landmarks.get("left_eye")
    right_eye = landmarks.get("right_eye")
    if not nose_points or not left_eye or not right_eye:
        return None

    nose_x = np.mean([p[0] for p in nose_points])
    left_eye_x = np.mean([p[0] for p in left_eye])
    right_eye_x = np.mean([p[0] for p in right_eye])

    left_dist = abs(nose_x - left_eye_x)
    right_dist = abs(nose_x - right_eye_x)
    smaller = min(left_dist, right_dist)
    larger = max(left_dist, right_dist)

    if smaller < 1e-3:
        return float("inf")
    return larger / smaller


def _check_face_pose(landmarks):
    """Reject a face turned too far from the camera for reliable recognition."""
    ratio = _pose_skew_ratio(landmarks)
    if ratio is not None and ratio > POSE_RATIO_THRESHOLD:
        return "bad_angle"
    return None


def _haversine_distance_meters(lat1, lon1, lat2, lon2):
    earth_radius_m = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * earth_radius_m * math.asin(math.sqrt(a))


def _login_throttle_key(username):
    return (username.lower(), request.remote_addr or "unknown")


def _login_lockout_remaining(username):
    """Seconds left before this username/IP may try again, or 0 if it may try now."""
    record = LOGIN_ATTEMPTS.get(_login_throttle_key(username))
    if not record:
        return 0

    failures, first_failure_at = record
    elapsed = time.time() - first_failure_at
    if elapsed > LOGIN_LOCKOUT_SECONDS:
        LOGIN_ATTEMPTS.pop(_login_throttle_key(username), None)
        return 0
    if failures < LOGIN_MAX_ATTEMPTS:
        return 0
    return int(LOGIN_LOCKOUT_SECONDS - elapsed) + 1


def _record_failed_login(username):
    key = _login_throttle_key(username)
    now = time.time()

    # Drop stale entries opportunistically so the dict can't grow without bound.
    for stale_key, (_, started_at) in list(LOGIN_ATTEMPTS.items()):
        if now - started_at > LOGIN_LOCKOUT_SECONDS:
            LOGIN_ATTEMPTS.pop(stale_key, None)

    failures, first_failure_at = LOGIN_ATTEMPTS.get(key, (0, now))
    LOGIN_ATTEMPTS[key] = (failures + 1, first_failure_at)


def _clear_failed_logins(username):
    LOGIN_ATTEMPTS.pop(_login_throttle_key(username), None)


def _prune_expired_sessions():
    now = time.time()
    expired = [token for token, s in ACTIVE_SESSIONS.items() if now - s["last_active"] > SESSION_TTL_SECONDS]
    for token in expired:
        ACTIVE_SESSIONS.pop(token, None)


def _get_owned_session(token):
    """Look up a session, pruning expired ones and enforcing that it belongs to the caller."""
    _prune_expired_sessions()
    session = ACTIVE_SESSIONS.get(token)
    if session is None or session["user_id"] != current_user.id:
        return None
    return session


def _eye_aspect_ratio(eye):
    a = np.linalg.norm(np.array(eye[1]) - np.array(eye[5]))
    b = np.linalg.norm(np.array(eye[2]) - np.array(eye[4]))
    c = np.linalg.norm(np.array(eye[0]) - np.array(eye[3]))
    return (a + b) / (2.0 * c)


def _smile_ratio(landmarks):
    left_eye_center = np.mean(landmarks["left_eye"], axis=0)
    right_eye_center = np.mean(landmarks["right_eye"], axis=0)
    eye_distance = np.linalg.norm(left_eye_center - right_eye_center)

    mouth_xs = [p[0] for p in landmarks["top_lip"]] + [p[0] for p in landmarks["bottom_lip"]]
    mouth_width = max(mouth_xs) - min(mouth_xs)

    return mouth_width / max(eye_distance, 1e-6)


def _new_liveness_state():
    return {
        "challenge": random.choice(LIVENESS_CHALLENGES),
        "eyes_closed_frames": 0,
        "blink_detected": False,
        "smile_frames": 0,
        "smile_detected": False,
        "smile_samples": [],
        "smile_baseline": None,
        "turn_frames": 0,
        "turn_detected": False,
        "seen_frames": 0,
        "attendance_marked": False,
    }


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def initialize_database():
    """Create tables and seed default batches/subjects/admin user if missing."""
    with app.app_context():
        db.create_all()

        for batch_name in BATCHES:
            get_or_create_batch(batch_name)

        if not db.session.execute(db.select(Subject)).first():
            default_subjects = [
                ("CS-301", "Artificial Intelligence"),
                ("CS-302", "Machine Learning"),
                ("CS-303", "Computer Vision"),
                ("CS-304", "Database Systems"),
                ("CS-305", "Operating Systems"),
                ("CS-306", "Computer Networks"),
                ("CS-307", "Software Engineering"),
                ("CS-308", "Data Structures & Algorithms"),
            ]
            db.session.add_all(
                Subject(subject_code=code, subject_name=name)
                for code, name in default_subjects
            )

        if not db.session.execute(db.select(User)).first():
            admin = User(username="admin", role="Admin")
            admin.set_password(os.environ.get("ADMIN_DEFAULT_PASSWORD", "admin123"))
            db.session.add(admin)

        db.session.commit()


def get_or_create_batch(name):
    batch = db.session.execute(db.select(Batch).where(Batch.name == name)).scalar_one_or_none()
    if batch is None:
        batch = Batch(name=name)
        db.session.add(batch)
        db.session.commit()
    return batch


def serialize_face_encoding(encoding):
    """Store only the raw numeric vector (never a picklable object) and encrypt it at rest."""
    raw = np.asarray(encoding, dtype=np.float64).tobytes()
    return _face_cipher.encrypt(raw)


def deserialize_face_encoding(blob):
    raw = _face_cipher.decrypt(bytes(blob))
    return np.frombuffer(raw, dtype=np.float64)


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if current_user.role != 'Admin':
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def _extract_face_encoding_from_upload(file_storage):
    """Read an uploaded photo in memory (never written to disk) and return
    (encoding_blob, error_message) -- exactly one of which will be set."""
    import face_recognition

    try:
        image = face_recognition.load_image_file(file_storage)
    except Exception:
        return None, "Could not read that file as an image."

    face_locations = face_recognition.face_locations(image)
    face_encodings = face_recognition.face_encodings(image, face_locations)

    if len(face_encodings) == 0:
        return None, "No face was detected in that photo."
    if len(face_encodings) > 1:
        return None, "Multiple faces were detected; upload a photo with exactly one face."

    return serialize_face_encoding(face_encodings[0]), None


def _resolve_attendance_file(file_path):
    """Resolve a query-string file path safely inside ATTENDANCE_ROOT, or return None.

    Accepts a path relative to ATTENDANCE_ROOT ("BatchA/July/Math_2026-07-14.csv"), which is
    what report URLs now carry, or the legacy project-relative form
    ("static/attendance/BatchA/...") so older bookmarked links keep working. Anything that
    resolves outside ATTENDANCE_ROOT is rejected.
    """
    if not file_path:
        return None

    abs_root = os.path.abspath(ATTENDANCE_ROOT)
    if os.path.isabs(file_path):
        candidates = [file_path]
    else:
        candidates = [os.path.join(abs_root, file_path), os.path.join(BASE_DIR, file_path)]

    for candidate in candidates:
        abs_file = os.path.abspath(candidate)
        if abs_file.startswith(abs_root + os.sep) and os.path.isfile(abs_file):
            return abs_file
    return None


def _sanitize_cell(value):
    """Guard against CSV/spreadsheet formula injection. A cell whose text begins with a
    formula-trigger character gets a leading single quote so Excel/Sheets/LibreOffice treat
    it as literal text instead of executing it (e.g. a student named '=HYPERLINK(...)')."""
    text = "" if value is None else str(value)
    if text[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + text
    return text


def _rows_to_xlsx(rows, sheet_title="Attendance"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    for row in rows:
        ws.append([_sanitize_cell(cell) for cell in row])
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def _rows_to_csv_buffer(rows):
    text_buffer = io.StringIO()
    csv.writer(text_buffer).writerows([_sanitize_cell(cell) for cell in row] for row in rows)
    return io.BytesIO(text_buffer.getvalue().encode("utf-8"))


XLSX_MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Generated charts are throwaway render artifacts -- the viewer loads one immediately after
# it is written. Anything older than this is swept on the next render so the folder can't
# grow without bound.
ANALYTICS_RETENTION_SECONDS = 60 * 60


def _prune_old_analytics_charts():
    now = time.time()
    for filename in os.listdir(ANALYTICS_ROOT):
        path = os.path.join(ANALYTICS_ROOT, filename)
        try:
            if os.path.isfile(path) and now - os.path.getmtime(path) > ANALYTICS_RETENTION_SECONDS:
                os.remove(path)
        except OSError:
            pass  # Another worker got there first, or the file is locked; harmless.


def _attendance_csv_relpath(batch_name, day):
    """Path, relative to ATTENDANCE_ROOT, of the CSV mirroring one batch-day."""
    return os.path.join(batch_name, MONTHS[day.month], f"{day.isoformat()}.csv")


def _write_batch_day_csv(batch, day):
    """Regenerate the on-disk CSV for one batch and day from the database.

    The database is the source of truth; this file is a human-readable mirror kept for the
    existing download/report tooling. It is rewritten in full on every check-in, so a
    student recognized late in the day simply moves from Absent to Present the next time
    it is written -- the file self-heals instead of drifting.
    """
    students = sorted(batch.students, key=lambda s: s.name)
    records = {
        r.student_id: r.check_in_time
        for r in db.session.execute(
            db.select(AttendanceRecord).where(
                AttendanceRecord.date == day,
                AttendanceRecord.student_id.in_([s.id for s in students] or [-1]),
            )
        ).scalars()
    }

    present = [(s.name, records[s.id]) for s in students if s.id in records]
    absent = [s.name for s in students if s.id not in records]

    rel_path = _attendance_csv_relpath(batch.name, day)
    abs_path = os.path.join(ATTENDANCE_ROOT, rel_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)

    with open(abs_path, mode='w', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(["Name", "Status", "Time"])
        for name, checked_in_at in sorted(present, key=lambda row: row[1]):
            writer.writerow([_sanitize_cell(name), "Present", checked_in_at])
        for name in absent:
            writer.writerow([_sanitize_cell(name), "Absent", "--"])
        writer.writerow([])
        writer.writerow(["Total Students", "Present Students", "Absent Students"])
        writer.writerow([len(students), len(present), len(absent)])

    return rel_path


def _record_check_in(student, when=None):
    """Mark a student present for the day. Returns (created, time_string).

    created is False when they were already checked in -- the unique constraint on
    (student_id, date) makes a repeat sighting a no-op rather than a duplicate row.
    """
    when = when or datetime.now()
    day = when.date()

    existing = db.session.execute(
        db.select(AttendanceRecord).where(
            AttendanceRecord.student_id == student.id, AttendanceRecord.date == day
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False, existing.check_in_time

    time_string = when.strftime("%H:%M:%S")
    db.session.add(
        AttendanceRecord(student_id=student.id, date=day, check_in_time=time_string)
    )
    db.session.commit()

    _write_batch_day_csv(student.batch, day)
    return True, time_string


def _parse_date_arg(raw, fallback):
    try:
        return date_cls.fromisoformat(raw)
    except (TypeError, ValueError):
        return fallback


def _dashboard_range():
    """(start, end) for the dashboard, from query args, defaulting to the last 30 days."""
    today = date_cls.today()
    end = _parse_date_arg(request.args.get("end"), today)
    start = _parse_date_arg(request.args.get("start"), end - timedelta(days=29))
    if start > end:
        start, end = end, start
    return start, end


def _records_in_range(start, end, batch_name=None):
    """Attendance records joined to their student and batch, oldest first."""
    query = (
        db.select(AttendanceRecord, Student, Batch)
        .join(Student, AttendanceRecord.student_id == Student.id)
        .join(Batch, Student.batch_id == Batch.id)
        .where(AttendanceRecord.date >= start, AttendanceRecord.date <= end)
        .order_by(AttendanceRecord.date, AttendanceRecord.check_in_time)
    )
    if batch_name:
        query = query.where(Batch.name == batch_name)
    return db.session.execute(query).all()


def _active_dates_by_batch(start, end):
    """Dates on which each batch actually ran a session.

    This is the denominator for attendance rates. A batch that took no attendance on a day
    (holiday, no class, nobody started a session) must not count that day against its
    students, so "school days" is derived from the data rather than from the calendar.
    """
    rows = db.session.execute(
        db.select(Batch.name, AttendanceRecord.date)
        .join(Student, Student.batch_id == Batch.id)
        .join(AttendanceRecord, AttendanceRecord.student_id == Student.id)
        .where(AttendanceRecord.date >= start, AttendanceRecord.date <= end)
        .distinct()
    ).all()

    active = defaultdict(set)
    for batch_name, day in rows:
        active[batch_name].add(day)
    return active


def _build_trend_chart(present_by_day, roster_size, start, end):
    """Line chart of daily attendance rate per batch. Returns a static-relative path, or
    None when there's nothing to plot."""
    if not present_by_day:
        return None

    series = defaultdict(dict)
    for (batch_name, day), present_ids in present_by_day.items():
        total = roster_size.get(batch_name, 0)
        if total:
            series[batch_name][day] = 100 * len(present_ids) / total

    if not series:
        return None

    fig, axis = plt.subplots(figsize=(10, 4.5))
    for batch_name in sorted(series):
        days = sorted(series[batch_name])
        axis.plot(days, [series[batch_name][d] for d in days], marker="o", label=batch_name)

    axis.set_ylim(0, 105)
    axis.set_ylabel("Attendance rate (%)")
    axis.set_title(f"Attendance rate: {start.isoformat()} to {end.isoformat()}")
    axis.grid(True, axis="y", alpha=0.3)
    axis.legend()
    fig.autofmt_xdate()
    fig.tight_layout()

    _prune_old_analytics_charts()
    stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
    filename = f"trend_{start.isoformat()}_{end.isoformat()}_{stamp}.png"
    fig.savefig(os.path.join(ANALYTICS_ROOT, filename))
    plt.close(fig)
    return f"generated_analytics/{filename}"


def _is_safe_redirect_target(target):
    """Only allow redirects to same-site relative paths, to prevent open-redirect phishing.
    Rejects absolute URLs, protocol-relative URLs (//evil.com), and backslash tricks."""
    if not target:
        return False
    # Normalize backslashes so browsers can't reinterpret \\evil.com as //evil.com
    target = target.replace('\\', '/')
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith('/') and not target.startswith('//')


@app.route('/')
def home():
    return render_template('index.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('home'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        lockout_remaining = _login_lockout_remaining(username)
        if lockout_remaining:
            flash(
                f"Too many failed sign-in attempts. Try again in "
                f"{max(lockout_remaining // 60, 1)} minute(s).",
                "error",
            )
            return redirect(url_for('login'))

        user = db.session.execute(db.select(User).where(User.username == username)).scalar_one_or_none()

        if user is None or not user.check_password(password):
            _record_failed_login(username)
            flash("Invalid username or password.", "error")
            return redirect(url_for('login'))

        _clear_failed_logins(username)
        login_user(user)
        next_target = request.form.get('next', '')
        if _is_safe_redirect_target(next_target):
            return redirect(next_target)
        return redirect(url_for('home'))

    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('home'))


@app.route('/change_password', methods=['GET', 'POST'])
@login_required
def change_password():
    if request.method == 'POST':
        current_password = request.form.get('current_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not current_user.check_password(current_password):
            flash("Current password is incorrect.", "error")
        elif new_password != confirm_password:
            flash("New passwords do not match.", "error")
        elif len(new_password) < 8:
            flash("New password must be at least 8 characters.", "error")
        else:
            current_user.set_password(new_password)
            db.session.commit()
            flash("Password updated successfully.", "success")
            return redirect(url_for('home'))

    return render_template('change_password.html')


@app.route('/take_attendance', methods=['GET'])
@login_required
def take_attendance():
    total_students = db.session.scalar(db.select(db.func.count()).select_from(Student)) or 0
    subjects = db.session.execute(
        db.select(Subject)
        .where(Subject.is_active.is_(True))
        .order_by(Subject.subject_code)
    ).scalars().all()
    return render_template(
        'start_session.html',
        total_students=total_students,
        subjects=subjects,
        today=date_cls.today(),
        geofence_enabled=GEOFENCE_ENABLED,
    )


@app.route('/start_attendance', methods=['POST'])
@login_required
def start_attendance():
    """Open a live session for one selected subject."""
    raw_subject_id = request.form.get('subject_id', '').strip()
    try:
        subject_id = int(raw_subject_id)
    except ValueError:
        subject_id = None

    subject = db.session.get(Subject, subject_id) if subject_id is not None else None
    if subject is None or not subject.is_active:
        flash("Please select a valid active subject.", "error")
        return redirect(url_for('take_attendance'))

    all_students = db.session.execute(db.select(Student)).scalars().all()

    match_pool_ids, match_pool_names, match_pool_encodings = [], [], []
    for s in all_students:
        try:
            match_pool_encodings.append(deserialize_face_encoding(s.face_encoding))
        except InvalidToken:
            # Encrypted with a different FACE_VECTOR_ENCRYPTION_KEY than is currently set;
            # skip this student rather than fail the whole session for everyone else.
            print(f"WARNING: could not decrypt face data for student id={s.id} ({s.name}); skipping.")
            continue
        match_pool_ids.append(s.id)
        match_pool_names.append(s.name)

    if not match_pool_encodings:
        flash(
            "No usable face data is registered. If students exist but their encodings can't "
            "be decrypted, FACE_VECTOR_ENCRYPTION_KEY has changed since they were registered "
            "-- restore the original key or re-register them.",
            "error",
        )
        return redirect(url_for('take_attendance'))

    class_session = attendance_service.start_class_session(subject.id)
    token = secrets.token_urlsafe(32)
    _prune_expired_sessions()
    ACTIVE_SESSIONS[token] = {
        "user_id": current_user.id,
        "class_session_id": class_session.id,
        "subject_code": subject.subject_code,
        "subject_name": subject.subject_name,
        "checked_in": [],
        "liveness_status": {},
        "match_pool_ids": match_pool_ids,
        "match_pool_names": match_pool_names,
        "match_pool_encodings": match_pool_encodings,
        "location_verified": not GEOFENCE_ENABLED,
        "last_active": time.time(),
    }

    return render_template(
        'attendance_session.html',
        attendance_token=token,
        class_session_id=class_session.id,
        subject_code=subject.subject_code,
        subject_name=subject.subject_name,
        frame_interval_ms=FRAME_INTERVAL_MS,
        total_students=len(match_pool_ids),
        today=date_cls.today(),
        geofence_enabled=GEOFENCE_ENABLED,
    )


@app.route('/api/verify_location', methods=['POST'])
@csrf.exempt
@login_required
def api_verify_location():
    payload = request.get_json(silent=True) or {}
    token = payload.get('attendance_token', '')

    session = _get_owned_session(token)
    if session is None:
        return jsonify(status="error", message="This attendance session has expired. Please restart."), 404

    if not GEOFENCE_ENABLED:
        session["location_verified"] = True
        return jsonify(status="success", message="Location check not required.")

    try:
        latitude = float(payload.get('latitude'))
        longitude = float(payload.get('longitude'))
    except (TypeError, ValueError):
        return jsonify(status="error", message="Could not read your device location."), 400

    distance = _haversine_distance_meters(latitude, longitude, GEOFENCE_LATITUDE, GEOFENCE_LONGITUDE)

    if distance > GEOFENCE_RADIUS_METERS:
        session["location_verified"] = False
        return jsonify(
            status="error",
            message=(
                f"You appear to be about {int(distance)}m from the allowed location "
                f"(must be within {int(GEOFENCE_RADIUS_METERS)}m). Attendance can't be taken here."
            ),
        ), 403

    session["location_verified"] = True
    return jsonify(status="success", message="Location verified.")


@app.route('/api/process_frame', methods=['POST'])
@csrf.exempt
@login_required
def api_process_frame():
    import cv2
    import face_recognition

    payload = request.get_json(silent=True) or {}
    token = payload.get('attendance_token', '')
    image_data = payload.get('image_data', '')

    session = _get_owned_session(token)
    if session is None:
        return jsonify(status="error", message="This attendance session has expired. Please restart."), 404

    class_session_id = session["class_session_id"]
    class_session = db.session.get(ClassSession, class_session_id)
    if class_session is None or class_session.status != "active":
        ACTIVE_SESSIONS.pop(token, None)
        return jsonify(status="error", message="This class session is no longer active."), 409

    if not session.get("location_verified"):
        return jsonify(status="error", message="Location not verified for this session yet."), 403

    if not image_data:
        return jsonify(status="error", message="No image received."), 400

    try:
        encoded = image_data.split(',', 1)[1] if ',' in image_data else image_data
        raw_bytes = base64.b64decode(encoded)
        frame_array = np.frombuffer(raw_bytes, dtype=np.uint8)
        frame = cv2.imdecode(frame_array, cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("Could not decode image")
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    except Exception:
        return jsonify(status="error", message="Received an invalid image frame."), 400

    session["last_active"] = time.time()

    match_pool_encodings = session["match_pool_encodings"]
    match_pool_ids = session["match_pool_ids"]
    match_pool_names = session["match_pool_names"]
    liveness_status = session["liveness_status"]
    checked_in = session["checked_in"]

    face_locations = face_recognition.face_locations(rgb_frame)
    face_encodings = face_recognition.face_encodings(rgb_frame, face_locations)
    # face_locations must be passed explicitly: without it face_landmarks re-runs its own
    # detection, and the results are not guaranteed to come back in the same order (or even
    # the same count) as face_locations. The zip below would then pair one person's encoding
    # with another person's landmarks, letting B's blink mark A present.
    face_landmarks_list = face_recognition.face_landmarks(rgb_frame, face_locations)

    recognized_student = None
    recognized_student_id = None
    message = "No face detected."

    for location, face_encoding, landmarks in zip(face_locations, face_encodings, face_landmarks_list):
        quality_issue = _check_frame_quality(cv2, frame, location) or _check_face_pose(landmarks)
        if quality_issue:
            message = QUALITY_MESSAGES[quality_issue]
            continue

        # 1:N search: closest encoding across every registered student, gated by an
        # explicit distance tolerance rather than face_recognition's default threshold.
        best_match_index = None
        best_distance = None
        confidence = None
        if match_pool_encodings:
            distances = face_recognition.face_distance(match_pool_encodings, face_encoding)
            best_match_index = int(np.argmin(distances))
            best_distance = float(distances[best_match_index])
            confidence = round(max(0.0, min(1.0, 1.0 - best_distance)), 4)

        if best_match_index is None or best_distance >= UNCERTAIN_MATCH_TOLERANCE:
            attendance_service.log_review_detection(
                class_session_id,
                suggested_student_id=None,
                confidence=None,
                reason="Unknown face",
            )
            message = "Unknown face queued for manual review."
            continue

        if best_distance >= FACE_MATCH_TOLERANCE:
            attendance_service.log_review_detection(
                class_session_id,
                suggested_student_id=match_pool_ids[best_match_index],
                confidence=confidence,
                reason="Uncertain match",
            )
            message = "Uncertain match queued for manual review."
            continue

        name = match_pool_names[best_match_index]
        recognized_student = name
        recognized_student_id = match_pool_ids[best_match_index]

        if recognized_student_id not in liveness_status:
            liveness_status[recognized_student_id] = _new_liveness_state()

        state = liveness_status[recognized_student_id]
        challenge = state["challenge"]
        action_verb, action_past = LIVENESS_VERBS[challenge]
        # Set by a challenge that needs to say something other than "please <verb>" -- currently
        # only the smile calibration window.
        prompt_override = None

        state["seen_frames"] += 1

        if not LIVENESS_REQUIRED:
            # Recognition alone is the whole check. Still require RECOGNITION_FRAMES sightings
            # so one bad frame can't commit a row for the wrong student.
            liveness_confirmed = state["seen_frames"] >= RECOGNITION_FRAMES
            action_past = "recognized"
            prompt_override = f"Recognized {name}. Hold still..."
        elif challenge == "blink":
            avg_ear = (
                _eye_aspect_ratio(landmarks["left_eye"]) + _eye_aspect_ratio(landmarks["right_eye"])
            ) / 2.0

            if avg_ear < BLINK_THRESHOLD:
                state["eyes_closed_frames"] += 1
            else:
                if state["eyes_closed_frames"] >= BLINK_FRAMES:
                    state["blink_detected"] = True
                state["eyes_closed_frames"] = 0

            liveness_confirmed = state["blink_detected"]
        elif challenge == "smile":
            smile_ratio = _smile_ratio(landmarks)

            if state["smile_baseline"] is None:
                # Calibration window: learn this student's resting mouth width before asking
                # them to smile. The prompt below says "hold still" during these frames, so
                # they aren't told to smile until there's a baseline to compare against.
                state["smile_samples"].append(smile_ratio)
                if len(state["smile_samples"]) >= SMILE_BASELINE_FRAMES:
                    # Minimum, not mean: a student who grins through part of calibration would
                    # drag a mean upward and then be unable to clear their own inflated bar.
                    state["smile_baseline"] = min(state["smile_samples"])
                prompt_override = f"Recognized {name}. Hold still for a moment..."
            else:
                # Keep tracking downward. If they were still smiling when calibration ended,
                # the baseline is too high; the first relaxed frame corrects it.
                state["smile_baseline"] = min(state["smile_baseline"], smile_ratio)

                if smile_ratio > state["smile_baseline"] * SMILE_RISE_FACTOR:
                    state["smile_frames"] += 1
                    if state["smile_frames"] >= SMILE_FRAMES:
                        state["smile_detected"] = True
                else:
                    state["smile_frames"] = 0

            liveness_confirmed = state["smile_detected"]
        else:  # "turn_head"
            skew_ratio = _pose_skew_ratio(landmarks)

            # Below TURN_RATIO_THRESHOLD: not turned enough. Above POSE_RATIO_THRESHOLD: the
            # quality gate already rejected this frame before we got here, so this branch only
            # ever sees the "moderately turned" window in between.
            if skew_ratio is not None and skew_ratio > TURN_RATIO_THRESHOLD:
                state["turn_frames"] += 1
                if state["turn_frames"] >= TURN_FRAMES:
                    state["turn_detected"] = True
            else:
                state["turn_frames"] = 0

            liveness_confirmed = state["turn_detected"]

        if liveness_confirmed and not state["attendance_marked"]:
            student = db.session.get(Student, recognized_student_id)
            if student is None:
                # Deleted from another tab mid-session.
                message = f"Recognized {name}, but that student no longer exists."
                continue

            created, attendance_record = attendance_service.record_session_check_in(
                student.id,
                class_session_id,
                confidence=confidence,
                status="present",
            )
            marked_at = attendance_record.check_in_time
            batch_name = student.batch.name

            state["blink_detected"] = False
            state["smile_detected"] = False
            state["turn_detected"] = False
            state["attendance_marked"] = True

            checked_in.insert(0, {
                "student_id": student.id,
                "name": name,
                "batch": batch_name,
                "time": marked_at,
            })

            if created:
                message = f"{name} {action_past}! Marked present for {batch_name}."
            else:
                message = f"{name} was already marked present for this session at {marked_at}."
        elif state["attendance_marked"]:
            message = f"{name} is already marked present."
        else:
            message = prompt_override or f"Recognized {name}. Please {action_verb} to confirm."

    pending_review_count = db.session.scalar(
        db.select(db.func.count())
        .select_from(SessionDetection)
        .where(
            SessionDetection.class_session_id == class_session_id,
            SessionDetection.resolution_status == "pending",
        )
    ) or 0

    return jsonify(
        status="success",
        message=message,
        recognized_student=recognized_student,
        recognized_student_id=recognized_student_id,
        checked_in_count=len(checked_in),
        checked_in=checked_in[:10],
        pending_review_count=pending_review_count,
    )


@app.route('/api/end_session', methods=['POST'])
@csrf.exempt
@login_required
def api_end_session():
    """Close the live camera session and send the operator to manual review."""
    payload = request.get_json(silent=True) or {}
    token = payload.get('attendance_token', '')

    session = _get_owned_session(token)
    if session is None:
        return jsonify(status="error", message="This attendance session has expired."), 404

    class_session_id = session["class_session_id"]
    checked_in_count = len(session["checked_in"])
    ACTIVE_SESSIONS.pop(token, None)

    next_url = url_for('review_session', session_id=class_session_id)
    return jsonify(status="success", checked_in_count=checked_in_count, next_url=next_url)


@app.route('/sessions/<int:session_id>/review', methods=['GET'])
@login_required
def review_session(session_id):
    class_session = db.session.get(ClassSession, session_id)
    if class_session is None:
        abort(404)

    students = db.session.execute(
        db.select(Student).order_by(Student.name)
    ).scalars().all()
    attendance_by_student = {
        record.student_id: record
        for record in db.session.execute(
            db.select(AttendanceRecord).where(
                AttendanceRecord.class_session_id == session_id
            )
        ).scalars()
    }
    pending_detections = db.session.execute(
        db.select(SessionDetection)
        .where(
            SessionDetection.class_session_id == session_id,
            SessionDetection.resolution_status == "pending",
        )
        .order_by(SessionDetection.id)
    ).scalars().all()

    return render_template(
        'session_review.html',
        class_session=class_session,
        students=students,
        attendance_by_student=attendance_by_student,
        pending_detections=pending_detections,
    )


@app.route(
    '/sessions/<int:session_id>/detections/<int:detection_id>/resolve',
    methods=['POST'],
)
@login_required
def resolve_session_detection(session_id, detection_id):
    class_session = db.session.get(ClassSession, session_id)
    detection = db.session.get(SessionDetection, detection_id)
    if class_session is None or detection is None or detection.class_session_id != session_id:
        abort(404)

    action = request.form.get('action', '')
    raw_student_id = request.form.get('student_id', '').strip()
    try:
        student_id = int(raw_student_id) if raw_student_id else None
        attendance_service.resolve_detection(detection_id, action, student_id)
    except ValueError as error:
        flash(f"Could not resolve detection: {error}", "error")
        return redirect(url_for('review_session', session_id=session_id))

    if action == "assign":
        flash("Detection assigned to the selected student.", "success")
    else:
        flash("Detection dismissed.", "success")
    return redirect(url_for('review_session', session_id=session_id))


@app.route('/sessions/<int:session_id>/finalize', methods=['POST'])
@login_required
def finalize_session(session_id):
    present_student_ids = request.form.getlist('present_student_ids', type=int)
    try:
        summary = attendance_service.finalize_class_session(
            session_id,
            present_student_ids=set(present_student_ids),
        )
    except ValueError as error:
        flash(f"Could not finalize session: {error}", "error")
        return redirect(url_for('review_session', session_id=session_id))

    flash(
        "Session finalized: "
        f"{summary['present']} present, {summary['absent']} absent, "
        f"{summary['total']} total.",
        "success",
    )
    return redirect(url_for('review_session', session_id=session_id))


@app.route('/sessions/<int:session_id>/cancel', methods=['POST'])
@login_required
def cancel_session(session_id):
    class_session = db.session.get(ClassSession, session_id)
    if class_session is None:
        abort(404)
    if class_session.status != "active":
        flash("Only an active session can be cancelled.", "error")
        return redirect(url_for('review_session', session_id=session_id))

    try:
        attendance_service.cancel_class_session(session_id)
    except ValueError as error:
        flash(f"Could not cancel session: {error}", "error")
        return redirect(url_for('review_session', session_id=session_id))

    for token, active_session in list(ACTIVE_SESSIONS.items()):
        if active_session.get("class_session_id") == session_id:
            ACTIVE_SESSIONS.pop(token, None)

    flash("Session cancelled. No absences were recorded.", "success")
    return redirect(url_for('take_attendance'))


@app.route("/attendance_report")
@admin_required
def attendance_report():
    """Admin dashboard: today at a glance, per-student rates, day-by-day history, trend."""
    start, end = _dashboard_range()
    batch_filter = request.args.get("batch", "").strip()
    if batch_filter and batch_filter not in BATCHES:
        batch_filter = ""

    today = date_cls.today()
    students = db.session.execute(
        db.select(Student).join(Batch).order_by(Batch.name, Student.name)
    ).scalars().all()
    if batch_filter:
        students = [s for s in students if s.batch.name == batch_filter]

    # --- Today at a glance -------------------------------------------------------------
    todays_records = {
        record.student_id: record.check_in_time
        for record in db.session.execute(
            db.select(AttendanceRecord).where(AttendanceRecord.date == today)
        ).scalars()
    }

    today_by_batch = {}
    for student in students:
        stats = today_by_batch.setdefault(
            student.batch.name, {"batch": student.batch.name, "total": 0, "present": 0}
        )
        stats["total"] += 1
        if student.id in todays_records:
            stats["present"] += 1
    for stats in today_by_batch.values():
        stats["absent"] = stats["total"] - stats["present"]
        stats["rate"] = round(100 * stats["present"] / stats["total"], 1) if stats["total"] else 0.0
    today_summary = sorted(today_by_batch.values(), key=lambda row: row["batch"])

    recent_check_ins = sorted(
        (
            {
                "name": student.name,
                "batch": student.batch.name,
                "time": todays_records[student.id],
            }
            for student in students
            if student.id in todays_records
        ),
        key=lambda row: row["time"],
        reverse=True,
    )[:15]

    # --- History and per-student rates over the selected range -------------------------
    rows = _records_in_range(start, end, batch_filter or None)
    active_dates = _active_dates_by_batch(start, end)

    present_by_day = defaultdict(set)          # (batch, date) -> {student_id}
    present_by_student = defaultdict(set)      # student_id -> {date}
    for record, student, batch in rows:
        present_by_day[(batch.name, record.date)].add(student.id)
        present_by_student[student.id].add(record.date)

    roster_size = defaultdict(int)
    for student in students:
        roster_size[student.batch.name] += 1

    history = []
    for (batch_name, day), present_ids in present_by_day.items():
        total = roster_size.get(batch_name, 0)
        present_count = len(present_ids)
        history.append({
            "date": day,
            "batch": batch_name,
            "present": present_count,
            "absent": max(total - present_count, 0),
            "total": total,
            "rate": round(100 * present_count / total, 1) if total else 0.0,
        })
    history.sort(key=lambda row: (row["date"], row["batch"]), reverse=True)

    student_rates = []
    for student in students:
        session_days = len(active_dates.get(student.batch.name, ()))
        days_present = len(present_by_student.get(student.id, ()))
        student_rates.append({
            "name": student.name,
            "batch": student.batch.name,
            "present": days_present,
            "session_days": session_days,
            "absent": max(session_days - days_present, 0),
            "rate": round(100 * days_present / session_days, 1) if session_days else None,
        })
    # Worst attendance first -- the point of this table is spotting who is falling behind.
    student_rates.sort(key=lambda row: (row["rate"] if row["rate"] is not None else 101, row["name"]))

    trend_image = _build_trend_chart(present_by_day, roster_size, start, end)

    return render_template(
        "dashboard.html",
        start=start,
        end=end,
        batches=BATCHES,
        batch_filter=batch_filter,
        today=today,
        today_summary=today_summary,
        recent_check_ins=recent_check_ins,
        history=history,
        student_rates=student_rates,
        trend_image=trend_image,
        total_records=len(rows),
    )


@app.route("/attendance_report/export")
@admin_required
def export_dashboard():
    """Download the day-by-day history currently shown on the dashboard."""
    start, end = _dashboard_range()
    batch_filter = request.args.get("batch", "").strip()
    if batch_filter and batch_filter not in BATCHES:
        batch_filter = ""
    fmt = request.args.get("format", "csv")

    rows = _records_in_range(start, end, batch_filter or None)
    if not rows:
        flash("No attendance records in that range.", "error")
        return redirect(url_for('attendance_report', start=start, end=end, batch=batch_filter))

    table = [["Date", "Batch", "Student", "Status", "Time"]]
    for record, student, batch in rows:
        table.append([
            record.date.isoformat(), batch.name, student.name, "Present", record.check_in_time
        ])

    scope = batch_filter or "all_batches"
    base_name = f"attendance_{scope}_{start.isoformat()}_to_{end.isoformat()}"

    if fmt == "xlsx":
        return send_file(
            _rows_to_xlsx(table), as_attachment=True,
            download_name=f"{base_name}.xlsx", mimetype=XLSX_MIMETYPE,
        )
    return send_file(
        _rows_to_csv_buffer(table), as_attachment=True,
        download_name=f"{base_name}.csv", mimetype="text/csv",
    )


@app.route("/attendance_report/day")
@login_required
def attendance_day():
    """Full present/absent roster for one batch on one day, derived from check-ins."""
    batch_name = request.args.get("batch", "").strip()
    day = _parse_date_arg(request.args.get("date"), None)
    if batch_name not in BATCHES or day is None:
        abort(404)

    batch = db.session.execute(db.select(Batch).where(Batch.name == batch_name)).scalar_one_or_none()
    if batch is None:
        abort(404)

    records = {
        r.student_id: r.check_in_time
        for r in db.session.execute(
            db.select(AttendanceRecord).where(AttendanceRecord.date == day)
        ).scalars()
    }

    roster = sorted(batch.students, key=lambda s: s.name)
    body_rows = [
        [s.name, "Present", records[s.id]] if s.id in records else [s.name, "Absent", "--"]
        for s in roster
    ]
    present_count = sum(1 for row in body_rows if row[1] == "Present")

    return render_template(
        "attendance_report.html",
        header=["Name", "Status", "Time"],
        rows=body_rows,
        summary={"Total": len(roster), "Present": present_count,
                 "Absent": len(roster) - present_count},
        title=f"{batch_name} — {day.isoformat()}",
        file=_attendance_csv_relpath(batch_name, day),
    )


@app.route("/attendance_report/file")
@login_required
def attendance_file():
    """View a single attendance CSV on disk, including subject-named files written by
    earlier versions of the app."""
    file_path = request.args.get("file", "")
    abs_file = _resolve_attendance_file(file_path)
    if abs_file is None:
        abort(404)

    with open(abs_file, newline='') as csvfile:
        reader = csv.reader(csvfile)
        rows = list(reader)

    # The last 3 rows are always [blank separator, totals header, totals values] (see writer above)
    filtered_rows = rows[:-3] if len(rows) > 3 else rows
    header = filtered_rows[0] if filtered_rows else []
    body_rows = filtered_rows[1:] if len(filtered_rows) > 1 else []

    # Calculate the summary
    total_students = len(body_rows)
    present_count = sum(1 for row in body_rows if 'Present' in row)
    absent_count = sum(1 for row in body_rows if 'Absent' in row)

    summary = {
        'Total': total_students,
        'Present': present_count,
        'Absent': absent_count
    }

    return render_template(
        'attendance_report.html', header=header, rows=body_rows, summary=summary,
        title=os.path.relpath(abs_file, ATTENDANCE_ROOT), file=file_path,
    )


@app.route("/attendance_report/download")
@login_required
def download_attendance_report():
    file_path = request.args.get("file", "")
    fmt = request.args.get("format", "csv")
    abs_file = _resolve_attendance_file(file_path)
    if abs_file is None:
        abort(404)

    base_name = os.path.splitext(os.path.basename(abs_file))[0]

    with open(abs_file, newline='') as csvfile:
        rows = list(csv.reader(csvfile))

    if fmt == "xlsx":
        buffer = _rows_to_xlsx(rows)
        return send_file(
            buffer, as_attachment=True, download_name=f"{base_name}.xlsx", mimetype=XLSX_MIMETYPE
        )

    if fmt == "csv":
        # Re-serialized through _rows_to_csv_buffer (not streamed raw) so the formula-injection
        # guard is applied to the downloaded file.
        buffer = _rows_to_csv_buffer(rows)
        return send_file(
            buffer, as_attachment=True, download_name=f"{base_name}.csv", mimetype="text/csv"
        )

    abort(400)

@app.route('/view_analytics')
@admin_required
def view_analytics():
    """Superseded by the dashboard, which now carries the trend chart and rate tables.
    Kept so older bookmarks and links don't dead-end."""
    return redirect(url_for('attendance_report'))


@app.route('/attendance_archive')
@admin_required
def attendance_archive():
    """Browse every attendance CSV on disk, newest first.

    Includes the subject-named files written by earlier versions ("Math_2025-05-24.csv")
    alongside the current daily files ("2026-07-31.csv"), so historical records stay
    readable even though subjects are no longer part of the flow.
    """
    entries = []
    for dirpath, _dirnames, filenames in os.walk(ATTENDANCE_ROOT):
        for filename in filenames:
            if not filename.endswith('.csv'):
                continue

            rel_path = os.path.relpath(os.path.join(dirpath, filename), ATTENDANCE_ROOT)
            parts = rel_path.split(os.sep)
            if len(parts) < 3:
                continue

            batch_name, month_name = parts[0], parts[1]
            stem = os.path.splitext(filename)[0]

            # Current format is "<date>.csv"; the legacy one is "<Subject>_<date>.csv".
            if "_" in stem:
                subject, _, date_part = stem.partition("_")
            else:
                subject, date_part = None, stem

            entries.append({
                "path": rel_path,
                "batch": batch_name,
                "month": month_name,
                "subject": subject,
                "date": date_part,
            })

    entries.sort(key=lambda row: (row["date"], row["batch"], row["subject"] or ""), reverse=True)
    return render_template('attendance_archive.html', entries=entries)


@app.route('/subjects')
@admin_required
def list_subjects():
    subjects = db.session.execute(
        db.select(Subject).order_by(Subject.subject_code)
    ).scalars().all()
    return render_template('subjects.html', subjects=subjects)


@app.route('/subjects/new', methods=['POST'])
@admin_required
def new_subject():
    subject_code = request.form.get('subject_code', '').strip().upper()
    subject_name = request.form.get('subject_name', '').strip()
    if not subject_code or not subject_name:
        flash("Please enter both a subject code and name.", "error")
        return redirect(url_for('list_subjects'))

    duplicate = db.session.execute(
        db.select(Subject).where(Subject.subject_code == subject_code)
    ).scalar_one_or_none()
    if duplicate:
        flash(f"A subject with code '{subject_code}' already exists.", "error")
        return redirect(url_for('list_subjects'))

    db.session.add(Subject(subject_code=subject_code, subject_name=subject_name))
    db.session.commit()
    flash(f"Added subject {subject_code}.", "success")
    return redirect(url_for('list_subjects'))


@app.route('/subjects/<int:subject_id>/toggle', methods=['POST'])
@admin_required
def toggle_subject(subject_id):
    subject = db.session.get(Subject, subject_id)
    if subject is None:
        abort(404)

    subject.is_active = not subject.is_active
    db.session.commit()
    status = "activated" if subject.is_active else "deactivated"
    flash(f"{subject.subject_code} {status}.", "success")
    return redirect(url_for('list_subjects'))


@app.route('/students')
@admin_required
def list_students():
    students = db.session.execute(
        db.select(Student).join(Batch).order_by(Batch.name, Student.name)
    ).scalars().all()
    return render_template('students.html', students=students)


@app.route('/students/new', methods=['GET', 'POST'])
@admin_required
def new_student():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        batch_name = request.form.get('batch', '')
        photo = request.files.get('photo')

        if not name:
            flash("Please enter a student name.", "error")
            return redirect(url_for('new_student'))
        if batch_name not in BATCHES:
            flash("Please select a valid batch.", "error")
            return redirect(url_for('new_student'))
        if not photo or not photo.filename:
            flash("Please upload a photo.", "error")
            return redirect(url_for('new_student'))

        encoding_blob, error = _extract_face_encoding_from_upload(photo)
        if error:
            flash(error, "error")
            return redirect(url_for('new_student'))

        batch_obj = get_or_create_batch(batch_name)

        duplicate = db.session.execute(
            db.select(Student).where(Student.name == name, Student.batch_id == batch_obj.id)
        ).scalar_one_or_none()
        if duplicate:
            flash(f"A student named '{name}' already exists in {batch_name}.", "error")
            return redirect(url_for('new_student'))

        db.session.add(Student(name=name, batch_id=batch_obj.id, face_encoding=encoding_blob))
        db.session.commit()
        flash(f"Added {name} to {batch_name}.", "success")
        return redirect(url_for('list_students'))

    return render_template('student_form.html', student=None, batches=BATCHES)


@app.route('/students/<int:student_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_student(student_id):
    student = db.session.get(Student, student_id)
    if student is None:
        abort(404)

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        batch_name = request.form.get('batch', '')
        photo = request.files.get('photo')

        if not name:
            flash("Please enter a student name.", "error")
            return redirect(url_for('edit_student', student_id=student_id))
        if batch_name not in BATCHES:
            flash("Please select a valid batch.", "error")
            return redirect(url_for('edit_student', student_id=student_id))

        batch_obj = get_or_create_batch(batch_name)

        duplicate = db.session.execute(
            db.select(Student).where(
                Student.name == name, Student.batch_id == batch_obj.id, Student.id != student.id
            )
        ).scalar_one_or_none()
        if duplicate:
            flash(f"A student named '{name}' already exists in {batch_name}.", "error")
            return redirect(url_for('edit_student', student_id=student_id))

        if photo and photo.filename:
            encoding_blob, error = _extract_face_encoding_from_upload(photo)
            if error:
                flash(error, "error")
                return redirect(url_for('edit_student', student_id=student_id))
            student.face_encoding = encoding_blob

        student.name = name
        student.batch_id = batch_obj.id
        db.session.commit()
        flash(f"Updated {name}.", "success")
        return redirect(url_for('list_students'))

    return render_template('student_form.html', student=student, batches=BATCHES)


@app.route('/students/<int:student_id>/delete', methods=['POST'])
@admin_required
def delete_student(student_id):
    student = db.session.get(Student, student_id)
    if student is None:
        abort(404)
    name = student.name
    db.session.delete(student)
    db.session.commit()
    flash(f"Deleted {name}.", "success")
    return redirect(url_for('list_students'))


if __name__ == '__main__':
    # Debug mode exposes the Werkzeug interactive debugger (a remote code execution console
    # if the app is ever reachable off-localhost). Off by default; opt in with FLASK_DEBUG=1.
    debug_mode = os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "yes")
    app.run(debug=debug_mode)
