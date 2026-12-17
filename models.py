from __future__ import annotations

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash


db = SQLAlchemy()


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="Teacher")

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Batch(db.Model):
    __tablename__ = "batches"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)

    students = db.relationship("Student", back_populates="batch", cascade="all, delete-orphan")


class Student(db.Model):
    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    student_number = db.Column(db.String(50), unique=True, nullable=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("batches.id"), nullable=False)
    face_encoding = db.Column(db.LargeBinary, nullable=False)

    batch = db.relationship("Batch", back_populates="students")
    attendance_records = db.relationship(
        "AttendanceRecord", back_populates="student", cascade="all, delete-orphan"
    )

    __table_args__ = (
        db.UniqueConstraint("name", "batch_id", name="uq_student_name_batch"),
    )


class Subject(db.Model):
    __tablename__ = "subjects"

    id = db.Column(db.Integer, primary_key=True)
    subject_code = db.Column(db.String(30), unique=True, nullable=False)
    subject_name = db.Column(db.String(120), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    sessions = db.relationship(
        "ClassSession", back_populates="subject", cascade="all, delete-orphan"
    )


class ClassSession(db.Model):
    __tablename__ = "class_sessions"

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False, index=True)
    session_date = db.Column(db.Date, nullable=False, index=True)
    start_time = db.Column(db.String(8), nullable=False)  # "HH:MM:SS"
    end_time = db.Column(db.String(8), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="active", index=True)  # active | completed | cancelled

    subject = db.relationship("Subject", back_populates="sessions")
    attendance_records = db.relationship(
        "AttendanceRecord", back_populates="class_session", cascade="all, delete-orphan"
    )
    detections = db.relationship(
        "SessionDetection", back_populates="class_session", cascade="all, delete-orphan"
    )


class AttendanceRecord(db.Model):
    """One student's attendance status for one specific class session."""

    __tablename__ = "attendance_records"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    class_session_id = db.Column(
        db.Integer, db.ForeignKey("class_sessions.id"), nullable=False, index=True
    )
    check_in_time = db.Column(db.String(8), nullable=False)  # "HH:MM:SS"
    status = db.Column(db.String(20), nullable=False, default="present")  # present | absent | needs_review
    confidence = db.Column(db.Float, nullable=True)

    student = db.relationship("Student", back_populates="attendance_records")
    class_session = db.relationship("ClassSession", back_populates="attendance_records")

    __table_args__ = (
        db.UniqueConstraint("student_id", "class_session_id", name="uq_attendance_student_session"),
    )


class SessionDetection(db.Model):
    """Unknown or uncertain face detections queued for operator review (never auto-marked present)."""

    __tablename__ = "session_detections"

    id = db.Column(db.Integer, primary_key=True)
    class_session_id = db.Column(
        db.Integer, db.ForeignKey("class_sessions.id"), nullable=False, index=True
    )
    detected_at = db.Column(db.String(8), nullable=False)  # "HH:MM:SS"
    suggested_student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True)
    confidence = db.Column(db.Float, nullable=True)
    reason = db.Column(db.String(120), nullable=False, default="Unknown face")
    resolution_status = db.Column(db.String(20), nullable=False, default="pending")  # pending | assigned | dismissed
    resolved_student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True)

    class_session = db.relationship("ClassSession", back_populates="detections")
    suggested_student = db.relationship("Student", foreign_keys=[suggested_student_id])
    resolved_student = db.relationship("Student", foreign_keys=[resolved_student_id])
