from __future__ import annotations

import calendar
import csv
import io
from datetime import date

from models import AttendanceRecord, ClassSession, Student, Subject, db


def sanitize_csv_cell(value):
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def rows_to_csv_bytes(rows: list[list[object]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in rows:
        writer.writerow([sanitize_csv_cell(cell) for cell in row])
    return buf.getvalue().encode("utf-8-sig")


def get_daily_attendance(target_date: date, subject_id: int | None = None) -> dict:
    """Return sessions on target_date (optionally filtered by subject) and their records."""
    sessions_q = (
        db.select(ClassSession)
        .where(ClassSession.session_date == target_date)
        .order_by(ClassSession.start_time.asc(), ClassSession.id.asc())
    )
    if subject_id:
        sessions_q = sessions_q.where(ClassSession.subject_id == subject_id)

    sessions = db.session.execute(sessions_q).scalars().all()
    students = db.session.execute(
        db.select(Student).order_by(Student.name.asc())
    ).scalars().all()

    session_ids = [s.id for s in sessions]
    records_by_key: dict[tuple[int, int], AttendanceRecord] = {}
    if session_ids:
        recs = db.session.execute(
            db.select(AttendanceRecord).where(
                AttendanceRecord.class_session_id.in_(session_ids)
            )
        ).scalars().all()
        for r in recs:
            records_by_key[(r.class_session_id, r.student_id)] = r

    session_blocks = []
    for sess in sessions:
        rows = []
        present_count = 0
        absent_count = 0
        unmarked_count = 0
        for st in students:
            rec = records_by_key.get((sess.id, st.id))
            if rec is not None:
                status = rec.status
                check_in = rec.check_in_time
                conf = rec.confidence
            else:
                status = "absent" if sess.status == "completed" else "unmarked"
                check_in = "-"
                conf = None

            if status == "present":
                present_count += 1
            elif status == "absent":
                absent_count += 1
            else:
                unmarked_count += 1

            rows.append(
                {
                    "student": st,
                    "status": status,
                    "check_in_time": check_in,
                    "confidence": conf,
                    "record_id": rec.id if rec else None,
                }
            )

        session_blocks.append(
            {
                "session": sess,
                "subject": sess.subject,
                "rows": rows,
                "present_count": present_count,
                "absent_count": absent_count,
                "unmarked_count": unmarked_count,
            }
        )

    return {
        "target_date": target_date,
        "sessions": session_blocks,
        "total_students": len(students),
    }


def get_monthly_report(year: int, month: int) -> dict:
    """Compute monthly attendance using ONLY completed (held/finalized) sessions."""
    last_day = calendar.monthrange(year, month)[1]
    start_date = date(year, month, 1)
    end_date = date(year, month, last_day)

    completed_sessions = db.session.execute(
        db.select(ClassSession)
        .where(
            ClassSession.session_date >= start_date,
            ClassSession.session_date <= end_date,
            ClassSession.status == "completed",
        )
        .order_by(ClassSession.session_date.asc(), ClassSession.start_time.asc())
    ).scalars().all()

    subjects = db.session.execute(
        db.select(Subject).order_by(Subject.subject_code.asc())
    ).scalars().all()
    students = db.session.execute(
        db.select(Student).order_by(Student.name.asc())
    ).scalars().all()

    sessions_by_subject: dict[int, list[int]] = {}
    for sess in completed_sessions:
        sessions_by_subject.setdefault(sess.subject_id, []).append(sess.id)

    # Include subjects that are active or had completed sessions in this month
    report_subjects = [
        subj
        for subj in subjects
        if subj.is_active or subj.id in sessions_by_subject
    ]

    completed_ids = [s.id for s in completed_sessions]
    present_pairs: set[tuple[int, int]] = set()
    if completed_ids:
        recs = db.session.execute(
            db.select(AttendanceRecord).where(
                AttendanceRecord.class_session_id.in_(completed_ids),
                AttendanceRecord.status == "present",
            )
        ).scalars().all()
        present_pairs = {(r.student_id, r.class_session_id) for r in recs}

    total_held_sessions = len(completed_sessions)

    student_rows = []
    for st in students:
        subject_cells = []
        total_attended = 0
        for subj in report_subjects:
            s_ids = sessions_by_subject.get(subj.id, [])
            held = len(s_ids)
            attended = sum(1 for sid in s_ids if (st.id, sid) in present_pairs)
            total_attended += attended
            pct = round((attended / held) * 100.0, 2) if held > 0 else None
            subject_cells.append(
                {
                    "subject_id": subj.id,
                    "subject_code": subj.subject_code,
                    "attended": attended,
                    "held": held,
                    "percentage": pct,
                }
            )

        overall_pct = (
            round((total_attended / total_held_sessions) * 100.0, 2)
            if total_held_sessions > 0
            else None
        )
        student_rows.append(
            {
                "student": st,
                "subjects": subject_cells,
                "total_attended": total_attended,
                "total_held": total_held_sessions,
                "overall_percentage": overall_pct,
            }
        )

    subject_summaries = []
    total_students = len(students)
    total_present_all = 0
    for subj in report_subjects:
        s_ids = sessions_by_subject.get(subj.id, [])
        held = len(s_ids)
        present_sum = sum(
            1
            for st in students
            for sid in s_ids
            if (st.id, sid) in present_pairs
        )
        total_present_all += present_sum
        possible = held * total_students
        class_pct = round((present_sum / possible) * 100.0, 2) if possible > 0 else None
        subject_summaries.append(
            {
                "subject": subj,
                "held_sessions": held,
                "total_present": present_sum,
                "total_possible": possible,
                "class_percentage": class_pct,
            }
        )

    overall_possible = total_held_sessions * total_students
    overall_class_pct = (
        round((total_present_all / overall_possible) * 100.0, 2)
        if overall_possible > 0
        else None
    )

    return {
        "year": year,
        "month": month,
        "month_label": f"{calendar.month_name[month]} {year}",
        "total_held_sessions": total_held_sessions,
        "total_students": total_students,
        "subjects": report_subjects,
        "student_rows": student_rows,
        "subject_summaries": subject_summaries,
        "overall_class_percentage": overall_class_pct,
    }


def daily_report_to_csv_bytes(daily_data: dict) -> bytes:
    rows: list[list[object]] = [
        ["Date", "Session ID", "Subject Code", "Subject Name", "Session Status", "Student ID", "Student Name", "Status", "Check-in Time", "Confidence"]
    ]
    d_str = daily_data["target_date"].isoformat()
    for block in daily_data["sessions"]:
        sess = block["session"]
        subj = block["subject"]
        for r in block["rows"]:
            st = r["student"]
            conf_str = f"{r['confidence']:.2f}" if r["confidence"] is not None else ""
            rows.append(
                [
                    d_str,
                    sess.id,
                    subj.subject_code,
                    subj.subject_name,
                    sess.status,
                    st.student_number or st.id,
                    st.name,
                    r["status"],
                    r["check_in_time"],
                    conf_str,
                ]
            )
    return rows_to_csv_bytes(rows)


def monthly_report_to_csv_bytes(monthly_data: dict) -> bytes:
    header = ["Student ID", "Student Name"]
    for subj in monthly_data["subjects"]:
        header.append(f"{subj.subject_code} (Attended/Held)")
        header.append(f"{subj.subject_code} (%)")
    header.extend(["Total Attended", "Total Held Sessions", "Overall (%)"])

    rows: list[list[object]] = [header]
    for sr in monthly_data["student_rows"]:
        st = sr["student"]
        row: list[object] = [st.student_number or st.id, st.name]
        for cell in sr["subjects"]:
            row.append(f"{cell['attended']}/{cell['held']}")
            row.append(f"{cell['percentage']:.2f}%" if cell["percentage"] is not None else "N/A")
        row.append(sr["total_attended"])
        row.append(sr["total_held"])
        row.append(
            f"{sr['overall_percentage']:.2f}%" if sr["overall_percentage"] is not None else "N/A"
        )
        rows.append(row)
    return rows_to_csv_bytes(rows)
