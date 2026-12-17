# VisionAttend — Project Instructions & Engineering Memory

## Project Overview
- **Name:** VisionAttend (renamed from AttendIQ)
- **Repository:** `https://github.com/AbdulRehman448/VisionAttend.git` (keep **Private** until upstream license & sample-data rights are verified)
- **Scope:** Single-classroom, laptop-webcam, subject-specific AI attendance system (2-day MVP).
- **Primary Workflow:** Login -> Manage students & face encodings -> Choose subject -> Start `ClassSession` -> Webcam recognition -> Session-specific attendance -> Review unknown/uncertain detections & finalize session -> Daily/monthly reports -> CSV export.

## Runtime & Tech Stack (Locked)
- **OS / Shell:** Windows + VS Code PowerShell
- **Python:** Global **Python 3.15** (`py -3.15`), no virtual environment (user preference).
- **Backend:** Flask, Flask-Login, Flask-SQLAlchemy, Flask-WTF (CSRF), SQLite (`attendance.db` with `DATABASE_URL` env fallback for future PostgreSQL deployment).
- **Computer Vision:** OpenCV (`opencv-python`), `face_recognition`, `dlib-bin`, `cryptography` (Fernet-encrypted face encodings at rest).
- **Frontend:** Existing Flask/Jinja templates + `static/css/style.css` (no Next.js/React rewrite).

## Explicit Non-Goals
- Do NOT rewrite in Next.js/React or switch to ANPR/traffic detection.
- Do NOT train a new face-recognition model or install TensorFlow/PyTorch/CUDA.
- Do NOT design multi-campus, parent portals, or automatic timetable schedulers.
- Do NOT deploy to Vercel (use localhost `127.0.0.1:5000` for MVP; container host like Render/Railway + PostgreSQL later).

## Critical Data & Business Rules
1. **Uniqueness:** Attendance is unique by `(student_id, class_session_id)` (`uq_attendance_student_session`), NOT by `(student_id, date)`. A student may attend multiple subject sessions on the same day.
2. **Monthly Percentage Denominator:** Count **only `completed` (held/finalized) `ClassSession` rows**. Exclude `active` and `cancelled` sessions.
3. **Unknown / Uncertain Faces:** Never auto-mark unknown or ambiguous detections present. Log them to `SessionDetection` (`resolution_status='pending'`) for manual operator review.
4. **No Premature Absences:** Never mark a student absent just because the camera failed to recognize them. Absences are created/finalized only when the operator reviews and finalizes a session.

## Security & Database Hygiene
- Never delete or overwrite `attendance.db`; always create a timestamped backup before any schema migration.
- Never commit `.env`, `*.db`, `*.db.*`, `*.bak.*`, `Photos/`, or `static/attendance/`.
- Preserve CSRF tokens on all POST forms and `@login_required` / `@admin_required` guards on protected routes.
- Do not fabricate fake demo records or claim tests passed without running them.

## Current Progress
- [x] Git baseline & private GitHub repo (`VisionAttend`) connected.
- [x] `.env` created with persistent `SECRET_KEY` and `FACE_VECTOR_ENCRYPTION_KEY`.
- [x] `models.py` updated (`Subject`, `ClassSession`, `SessionDetection`, `AttendanceRecord` on `class_session_id`).
- [x] `migrate_db.py` executed; `attendance.db` migrated with 8 seeded subjects (`CS-301`..`CS-308`).
- [x] `services/attendance_service.py` created and verified.
- [x] `services/report_service.py` created and verified.
- [x] `templates/subjects.html` created.
- [ ] Finish Step 11: fix `templates/base.html` (`VisionAttend` branding + restore `Students` link alongside `Subjects`), clean duplicate lines in `.gitignore`, and add `DATABASE_URL`, `UNCERTAIN_MATCH_TOLERANCE`, subject seeding, and `/subjects` routes to `app.py`.
- [ ] Step 12: Wire subject selection -> `ClassSession` -> session-specific webcam recognition -> `SessionDetection` review queue -> finalize/cancel session routes and templates.
- [ ] Step 13: Wire `services/report_service.py` into daily report, monthly report, CSV export, and overview dashboard.
- [ ] Step 14: End-to-end testing (multi-subject same day, duplicates, unknown faces, finalization, monthly math, CSV export, unauthorized access) + final `README.md`.
