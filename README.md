# VisionAttend

VisionAttend is an AI-powered, single-classroom, subject-specific attendance web app built
with Flask, OpenCV, `face_recognition`/`dlib`, SQLAlchemy, and SQLite.

**End-to-end flow:**  
`Login -> Enroll Students -> Select Subject -> Live Webcam Scan -> Review & Finalize Session -> Daily/Monthly Reports -> CSV Export`

VisionAttend is a local MVP for a teacher-operated classroom workflow. Face recognition
assists attendance taking; an operator reviews uncertain detections and finalizes each
session.

## Key Features

- **Authentication and access control:** Admin and Teacher roles, Werkzeug password
  hashing, Flask-WTF CSRF protection on form submissions, and login throttling after five
  failed attempts per username/IP for five minutes. The throttle is in memory and applies
  to a single running app process.
- **Student enrollment:** Admins enroll or update students with an uploaded or webcam
  captured photo. Image processing happens in memory; raw uploaded photos are not written
  to disk. Only the numeric 128-D face vector is stored, encrypted with Fernet.
- **Subject management:** Eight predefined Computer Science subjects are seeded when the
  database is empty. Admins can add subjects, activate or deactivate them, or delete them.
  Deleting a subject also deletes its linked sessions and records; the UI warns before
  proceeding.
- **Subject-specific attendance sessions:** Each class meeting is a `ClassSession`.
  Attendance is unique by `(student_id, class_session_id)`, so the same student may attend
  multiple subjects on one day, while repeat detections in one session do not create
  duplicate attendance rows.
- **Manual detection review:** Unknown and uncertain faces are added to the
  `SessionDetection` review queue and are never automatically marked present. A student is
  not marked absent just because the camera did not recognize them.
- **Session review and lifecycle:** Operators can assign or dismiss queued detections,
  adjust the present roster, and finalize a session as `completed`, which records the
  remaining students as absent. An active session can be cancelled as `cancelled` without
  recording absences. Admins can delete sessions and their related records.
- **Reports and exports:** An overview dashboard, date- and subject-filterable Daily
  Attendance report, Monthly Report, and daily/monthly CSV exports. Monthly percentages
  use only `completed` (held/finalized) sessions. CSV cells beginning with spreadsheet
  formula characters are prefixed to reduce formula injection risk.
- **Responsive interface and branding:** Responsive navigation and page layouts, with
  VisionAttend branding in the header, browser-tab favicon, and a three-column desktop
  footer that stacks on narrow screens.

## How the Face Recognition Pipeline Works

1. The browser captures a webcam frame every `FRAME_INTERVAL_MS = 700` milliseconds and
   sends it to the Flask app for processing.
2. OpenCV decodes the frame. Face crops are checked against the configured image-quality
   and pose heuristics: blur, brightness, and face angle.
3. `face_recognition` uses dlib's HOG face detector and a pretrained ResNet-34 model to
   produce a 128-dimensional numeric face encoding.
4. The live encoding is compared with registered student encodings using 1:N Euclidean
   distance. Smaller distance means a closer match:
   - **Confident match:** distance `< FACE_MATCH_TOLERANCE` (`0.55`). With the default
     `RECOGNITION_FRAMES = 2`, the student must be recognized in two frames before being
     marked present.
   - **Uncertain match:** distance `>= 0.55` and `< UNCERTAIN_MATCH_TOLERANCE` (`0.65`).
     It is queued in `session_detections` for operator review.
   - **Unknown face:** distance `>= 0.65` (or no registered encodings are available).
     It is queued for operator review without automatically marking anyone present.
5. Student vectors are serialized as numeric values and encrypted at rest using the
   `FACE_VECTOR_ENCRYPTION_KEY` Fernet key. The uploaded enrollment photo itself is not
   persisted by the application.

Active liveness challenges (blink, smile, or turn the head) are optional and disabled by
default: `LIVENESS_REQUIRED=0`. With liveness disabled, a photo or screen replay that
matches a registered face can pass the recognition flow. Use the system with an operator
watching the camera; recognition is not proof of a live person.

## Architecture & Database Schema

```text
VisionAttend/
├── app.py                         # Flask routes, webcam recognition, configuration
├── models.py                      # SQLAlchemy models
├── services/
│   ├── attendance_service.py      # Session, check-in, review, and finalization logic
│   └── report_service.py          # Daily/monthly reports and CSV generation
├── init_db.py                     # Create tables and seed initial records
├── migrate_db.py                  # Legacy SQLite schema migration
├── requirements.txt
├── .env.example
├── templates/                     # Flask/Jinja pages
└── static/                        # CSS, JavaScript, and VisionAttend brand assets
```

| Table | Purpose |
| --- | --- |
| `users` | Login accounts, hashed passwords, and `Admin` / `Teacher` roles. |
| `batches` | Student groupings (the defaults are `BatchA` and `BatchB`). |
| `students` | Student details and Fernet-encrypted face-vector bytes. |
| `subjects` | Subject code, name, and active state. |
| `class_sessions` | A subject-specific meeting, date, start/end times, and status. |
| `attendance_records` | One student's status and check-in for a class session. |
| `session_detections` | Unknown/uncertain detections awaiting manual resolution. |

The database enforces `UNIQUE (student_id, class_session_id)` on `attendance_records`.
Uniqueness is per class session, not per date, so two subjects on the same day produce
separate attendance records.

For each student, the overall monthly attendance percentage is:

`present records in completed sessions during the month / all completed sessions during the month * 100`

For example, if three sessions were finalized in a month and a student was present in two,
their overall percentage is `2 / 3 * 100 = 66.67%`. Active and cancelled sessions are
excluded. Subject percentages use the same formula restricted to that subject's completed
sessions.

## Tech Stack

- Python 3.15
- Flask, Flask-Login, Flask-SQLAlchemy, and Flask-WTF
- OpenCV, `face_recognition`, and `dlib` (the current local Python 3.15 environment uses
  the prebuilt `dlib-bin` distribution)
- NumPy
- Cryptography / Fernet
- SQLite, with a configurable `DATABASE_URL` for a future PostgreSQL deployment

The dependency manifest also includes `python-dotenv`, `matplotlib`, `openpyxl`, and
`face_recognition_models`. Note that `requirements.txt` currently declares `dlib`, while
the local Python 3.15 environment has `dlib-bin` installed; a fresh installation may need
the dependency entry aligned with the available prebuilt wheel to avoid building dlib.
No CMake step is needed in the current local environment.

## Windows Setup & Running Locally (PowerShell)

The commands below use the global Python 3.15 installation and keep the SQLite database
outside the repository.

1. Open PowerShell in the repository and install the dependencies:

   ```powershell
   cd "D:\5th Semester\AI Lab\Semester_Project\VisionAttend"
   py -3.15 --version
   py -3.15 -m pip install -r requirements.txt
   ```

   This project is run here with a prebuilt `dlib-bin` installation, so CMake is not part
   of the local setup. As noted above, the checked-in requirements currently specify
   `dlib`; on a fresh Python 3.15 installation, ensure that dependency is satisfied by a
   compatible prebuilt dlib distribution rather than attempting an unnecessary source
   build.

2. Create the external data directory and copy the example environment file only if you
   do not already have a `.env`:

   ```powershell
   New-Item -ItemType Directory -Force "D:\VisionAttend_Data"
   if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }
   ```

3. Generate persistent application and face-encryption keys:

   ```powershell
   py -3.15 -c "import secrets; print(secrets.token_urlsafe(32))"
   py -3.15 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   Put the first generated value in `.env` as `SECRET_KEY` and the second as
   `FACE_VECTOR_ENCRYPTION_KEY`. Keep these values private and retain the Fernet key:
   losing or changing it makes previously stored face vectors unreadable.

4. In `.env`, set the database URL and default admin password:

   ```dotenv
   DATABASE_URL=sqlite:///D:/VisionAttend_Data/attendance.db
   ADMIN_DEFAULT_PASSWORD=admin123
   ```

   Keep the generated `SECRET_KEY` and `FACE_VECTOR_ENCRYPTION_KEY` in the same file.
   Flask loads `.env` from the repository root, and environment variables take precedence
   over values in the file.

5. Initialize a new database:

   ```powershell
   py -3.15 init_db.py
   ```

   This creates the tables and seeds `BatchA`, `BatchB`, the eight default subjects, and an
   `admin` account if they are missing. The first-run default login is **`admin` /
   `admin123`** unless `ADMIN_DEFAULT_PASSWORD` was changed before initialization. Sign in
   and change the password using the Password page.

   **Legacy databases:** `init_db.py` creates missing tables; it is not a migration tool
   for an older attendance schema. `migrate_db.py` is for legacy SQLite databases and
   should only be used after making a timestamped backup. The current migration script
   hard-codes the repository-root `attendance.db`; it does not follow `DATABASE_URL`.
   Do not run it expecting it to migrate `D:\VisionAttend_Data\attendance.db` unless the
   script has first been adjusted to target that database.

6. Start the app and open it locally:

   ```powershell
   py -3.15 app.py
   ```

   Browse to <http://127.0.0.1:5000>. Use DB Browser for SQLite or a VS Code SQLite Viewer
   extension to inspect the live database at `D:\VisionAttend_Data\attendance.db`.

## Usage & Demo Workflow

1. Sign in as `admin` and change the default password. Admins can manage students,
   subjects, and reports; Teachers can run attendance and review sessions.
2. Add each student with a clear, single-face photo (or capture one from the enrollment
   webcam). The app processes the image in memory and stores only the encrypted vector.
3. Open **Attendance**, choose an active subject, and start the webcam session.
4. Allow camera access. The browser sends frames for recognition; confident matches are
   checked in to that subject's session, while unknown and uncertain detections enter the
   review queue.
5. End the camera session and open **Review Session**. Assign or dismiss detections and
   adjust the present roster as needed.
6. Finalize the session to record the operator-approved present/absent roster, or cancel
   the active session if it was not held. A cancelled session does not create absences.
7. Admins can review the overview dashboard, filter **Daily Attendance**, view the
   **Monthly Report**, and download daily or monthly CSV exports.

## Security, Privacy & Known Limitations

- Do not commit `.env`, `*.db`, `*.db.*`, `*.bak.*`, or biometric photos. Store the
  database outside the repository and create a timestamped backup before any legacy
  database migration.
- Enrollment photos are processed in memory and not saved by the app. Face vectors are
  encrypted at rest. The Fernet key must be kept separate and backed up securely; without
  the original key, registered vectors cannot be decrypted.
- `SECRET_KEY` and `FACE_VECTOR_ENCRYPTION_KEY` are required for persistent sessions and
  usable encrypted face data. If omitted, the app generates temporary keys for that
  process and prints a warning.
- The MVP is intended for `http://127.0.0.1:5000`. Browsers allow webcam access on
  localhost; public deployments should use HTTPS. The live-session state and login
  throttle are in process memory, so this app is not designed for multiple workers or
  serverless execution. For a cloud deployment, use a container host (for example,
  Render or Railway) with managed PostgreSQL rather than Vercel, and revisit session
  state, secrets, and operational security before deployment.
- Recognition can be affected by camera angle, lighting, image quality, and enrollment
  photos. The current scope is one classroom and one laptop-webcam workflow; manual review
  is the fallback for uncertain detections.
- Active liveness is off by default. A photo or screen replay can pass when recognition
  alone is used. Keep an operator present during attendance.
- No formal recognition accuracy benchmark or accuracy percentage is claimed. The app has
  been tested manually under controlled laptop-webcam conditions; results may differ with
  other cameras, people, lighting, and environments.
- Attribution and data rights still need verification: this project adapts an existing
  Flask/`face_recognition` starter repository. Keep the GitHub repository **Private** until
  the upstream license and sample-data rights are confirmed.

## Future Enhancements

- Move cloud deployments to managed PostgreSQL and externalize process-local session and
  throttling state.
- Add an automated pytest suite for attendance, review/finalization, reporting, and access
  control.
- Harden and validate active liveness challenges for supervised use cases.
- Add optional report charts and analytics.
