from __future__ import annotations

from datetime import date, datetime
from sqlalchemy.exc import IntegrityError

from models import (
    AttendanceRecord,
    ClassSession,
    SessionDetection,
    Student,
    Subject,
    db,
)


def start_class_session(subject_id: int, when: datetime | None = None) -> ClassSession:
    subject = db.session.get(Subject, subject_id)
    if subject is None or not subject.is_active:
        raise ValueError("Selected subject is invalid or inactive.")

    when = when or datetime.now()
    session_obj = ClassSession(
        subject_id=subject.id,
        session_date=when.date(),
        start_time=when.strftime("%H:%M:%S"),
        status="active",
    )
    db.session.add(session_obj)
    db.session.commit()
    return session_obj


def record_session_check_in(
    student_id: int,
    class_session_id: int,
    confidence: float | None = None,
    status: str = "present",
    when: datetime | None = None,
) -> tuple[bool, AttendanceRecord]:
    """Record a student's attendance for a specific ClassSession.

    Enforces (student_id, class_session_id) uniqueness. Returns (created, record).
    """
    existing = db.session.execute(
        db.select(AttendanceRecord).where(
            AttendanceRecord.student_id == student_id,
            AttendanceRecord.class_session_id == class_session_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False, existing

    when = when or datetime.now()
    record = AttendanceRecord(
        student_id=student_id,
        class_session_id=class_session_id,
        check_in_time=when.strftime("%H:%M:%S"),
        status=status,
        confidence=confidence,
    )
    db.session.add(record)
    try:
        db.session.commit()
        return True, record
    except IntegrityError:
        db.session.rollback()
        existing = db.session.execute(
            db.select(AttendanceRecord).where(
                AttendanceRecord.student_id == student_id,
                AttendanceRecord.class_session_id == class_session_id,
            )
        ).scalar_one()
        return False, existing


def log_review_detection(
    class_session_id: int,
    suggested_student_id: int | None,
    confidence: float | None,
    reason: str,
    when: datetime | None = None,
    dedupe_seconds: int = 5,
) -> SessionDetection:
    """Queue an unknown or uncertain detection for manual review without flooding."""
    when = when or datetime.now()
    now_str = when.strftime("%H:%M:%S")

    recent = db.session.execute(
        db.select(SessionDetection)
        .where(
            SessionDetection.class_session_id == class_session_id,
            SessionDetection.resolution_status == "pending",
            SessionDetection.suggested_student_id == suggested_student_id,
            SessionDetection.reason == reason,
        )
        .order_by(SessionDetection.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    if recent is not None:
        try:
            t_prev = datetime.strptime(recent.detected_at, "%H:%M:%S").time()
            t_now = when.time()
            delta = (
                (t_now.hour * 3600 + t_now.minute * 60 + t_now.second)
                - (t_prev.hour * 3600 + t_prev.minute * 60 + t_prev.second)
            )
            if 0 <= delta < dedupe_seconds:
                return recent
        except ValueError:
            pass

    item = SessionDetection(
        class_session_id=class_session_id,
        detected_at=now_str,
        suggested_student_id=suggested_student_id,
        confidence=confidence,
        reason=reason,
        resolution_status="pending",
    )
    db.session.add(item)
    db.session.commit()
    return item


def resolve_detection(
    detection_id: int, action: str, student_id: int | None = None
) -> SessionDetection:
    item = db.session.get(SessionDetection, detection_id)
    if item is None:
        raise ValueError("Detection item not found.")

    if action == "assign":
        if not student_id:
            raise ValueError("A student must be selected to assign this detection.")
        student = db.session.get(Student, student_id)
        if student is None:
            raise ValueError("Selected student does not exist.")
        item.resolution_status = "assigned"
        item.resolved_student_id = student.id
        db.session.commit()
        record_session_check_in(
            student_id=student.id,
            class_session_id=item.class_session_id,
            confidence=item.confidence,
            status="present",
        )
        return item

    if action == "dismiss":
        item.resolution_status = "dismissed"
        db.session.commit()
        return item

    raise ValueError("Unsupported detection action.")


def finalize_class_session(
    class_session_id: int,
    present_student_ids: set[int] | None = None,
    when: datetime | None = None,
) -> dict[str, int]:
    """Finalize a session: apply operator overrides, then mark unmarked students absent."""
    session_obj = db.session.get(ClassSession, class_session_id)
    if session_obj is None:
        raise ValueError("Class session not found.")
    if session_obj.status == "cancelled":
        raise ValueError("Cancelled sessions cannot be finalized.")

    when = when or datetime.now()
    end_str = when.strftime("%H:%M:%S")

    all_students = db.session.execute(db.select(Student)).scalars().all()
    existing_by_student = {
        rec.student_id: rec
        for rec in db.session.execute(
            db.select(AttendanceRecord).where(
                AttendanceRecord.class_session_id == class_session_id
            )
        ).scalars()
    }

    present_count = 0
    absent_count = 0

    for student in all_students:
        rec = existing_by_student.get(student.id)
        if present_student_ids is not None:
            target_status = "present" if student.id in present_student_ids else "absent"
        else:
            target_status = "present" if (rec and rec.status == "present") else "absent"

        if rec is None:
            db.session.add(
                AttendanceRecord(
                    student_id=student.id,
                    class_session_id=class_session_id,
                    check_in_time=end_str,
                    status=target_status,
                )
            )
        else:
            rec.status = target_status

        if target_status == "present":
            present_count += 1
        else:
            absent_count += 1

    session_obj.end_time = end_str
    session_obj.status = "completed"
    db.session.commit()

    return {
        "present": present_count,
        "absent": absent_count,
        "total": len(all_students),
    }


def cancel_class_session(class_session_id: int, when: datetime | None = None) -> ClassSession:
    session_obj = db.session.get(ClassSession, class_session_id)
    if session_obj is None:
        raise ValueError("Class session not found.")
    when = when or datetime.now()
    session_obj.end_time = when.strftime("%H:%M:%S")
    session_obj.status = "cancelled"
    db.session.commit()
    return session_obj
