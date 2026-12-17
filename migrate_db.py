from __future__ import annotations

import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "attendance.db")

DEFAULT_SUBJECTS = [
    ("CS-301", "Artificial Intelligence"),
    ("CS-302", "Machine Learning"),
    ("CS-303", "Computer Vision"),
    ("CS-304", "Database Systems"),
    ("CS-305", "Operating Systems"),
    ("CS-306", "Computer Networks"),
    ("CS-307", "Software Engineering"),
    ("CS-308", "Data Structures & Algorithms"),
]


def table_columns(conn: sqlite3.Connection, table_name: str) -> list[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return [row[1] for row in rows]


def migrate() -> None:
    if not os.path.exists(DB_PATH):
        raise FileNotFoundError(f"Database not found at {DB_PATH}. Run init_db.py first.")

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.execute("BEGIN;")

        # 1. Add student_number to students if missing
        student_cols = table_columns(conn, "students")
        if "student_number" not in student_cols:
            conn.execute("ALTER TABLE students ADD COLUMN student_number VARCHAR(50);")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_students_student_number "
            "ON students(student_number) WHERE student_number IS NOT NULL;"
        )

        # 2. Create subjects table & seed 8 default subjects if empty
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY,
                subject_code VARCHAR(30) NOT NULL UNIQUE,
                subject_name VARCHAR(120) NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT 1
            );
            """
        )
        subject_count = conn.execute("SELECT COUNT(*) FROM subjects;").fetchone()[0]
        if subject_count == 0:
            conn.executemany(
                "INSERT INTO subjects (subject_code, subject_name, is_active) VALUES (?, ?, 1);",
                DEFAULT_SUBJECTS,
            )

        # 3. Create class_sessions table
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS class_sessions (
                id INTEGER PRIMARY KEY,
                subject_id INTEGER NOT NULL REFERENCES subjects(id),
                session_date DATE NOT NULL,
                start_time VARCHAR(8) NOT NULL,
                end_time VARCHAR(8),
                status VARCHAR(20) NOT NULL DEFAULT 'active'
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_class_sessions_subject_id ON class_sessions(subject_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_class_sessions_session_date ON class_sessions(session_date);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_class_sessions_status ON class_sessions(status);"
        )

        # 4. Create session_detections table for unknown/uncertain review queue
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session_detections (
                id INTEGER PRIMARY KEY,
                class_session_id INTEGER NOT NULL REFERENCES class_sessions(id),
                detected_at VARCHAR(8) NOT NULL,
                suggested_student_id INTEGER REFERENCES students(id),
                confidence FLOAT,
                reason VARCHAR(120) NOT NULL DEFAULT 'Unknown face',
                resolution_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                resolved_student_id INTEGER REFERENCES students(id)
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_session_detections_class_session_id "
            "ON session_detections(class_session_id);"
        )

        # 5. Rebuild attendance_records if still using old (student_id, date) schema
        att_cols = table_columns(conn, "attendance_records")
        if "class_session_id" not in att_cols:
            conn.execute("ALTER TABLE attendance_records RENAME TO attendance_records_old;")
            conn.execute(
                """
                CREATE TABLE attendance_records (
                    id INTEGER PRIMARY KEY,
                    student_id INTEGER NOT NULL REFERENCES students(id),
                    class_session_id INTEGER NOT NULL REFERENCES class_sessions(id),
                    check_in_time VARCHAR(8) NOT NULL,
                    status VARCHAR(20) NOT NULL DEFAULT 'present',
                    confidence FLOAT,
                    CONSTRAINT uq_attendance_student_session UNIQUE (student_id, class_session_id)
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_attendance_records_student_id "
                "ON attendance_records(student_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_attendance_records_class_session_id "
                "ON attendance_records(class_session_id);"
            )

            old_rows = conn.execute(
                "SELECT id, student_id, date, check_in_time FROM attendance_records_old;"
            ).fetchall()

            if old_rows:
                conn.execute(
                    "INSERT OR IGNORE INTO subjects (subject_code, subject_name, is_active) "
                    "VALUES ('GEN-000', 'General (Migrated)', 1);"
                )
                gen_subject_id = conn.execute(
                    "SELECT id FROM subjects WHERE subject_code = 'GEN-000';"
                ).fetchone()[0]

                distinct_dates = sorted({row[2] for row in old_rows})
                date_to_session_id: dict[str, int] = {}
                for d in distinct_dates:
                    cur = conn.execute(
                        "INSERT INTO class_sessions (subject_id, session_date, start_time, end_time, status) "
                        "VALUES (?, ?, '09:00:00', '10:00:00', 'completed');",
                        (gen_subject_id, d),
                    )
                    date_to_session_id[d] = cur.lastrowid

                for _, student_id, d, check_in_time in old_rows:
                    conn.execute(
                        "INSERT INTO attendance_records "
                        "(student_id, class_session_id, check_in_time, status, confidence) "
                        "VALUES (?, ?, ?, 'present', NULL);",
                        (student_id, date_to_session_id[d], check_in_time),
                    )

                new_count = conn.execute("SELECT COUNT(*) FROM attendance_records;").fetchone()[0]
                if new_count != len(old_rows):
                    raise RuntimeError(
                        f"Migration row count mismatch: old={len(old_rows)}, new={new_count}"
                    )

            conn.execute("DROP TABLE attendance_records_old;")

        conn.commit()
        print("Migration completed successfully.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.close()


if __name__ == "__main__":
    migrate()
