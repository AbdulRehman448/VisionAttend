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
    batch_id = db.Column(db.Integer, db.ForeignKey("batches.id"), nullable=False)
    face_encoding = db.Column(db.LargeBinary, nullable=False)

    batch = db.relationship("Batch", back_populates="students")
    attendance_records = db.relationship(
        "AttendanceRecord", back_populates="student", cascade="all, delete-orphan"
    )

    __table_args__ = (
        db.UniqueConstraint("name", "batch_id", name="uq_student_name_batch"),
    )


class AttendanceRecord(db.Model):
    """One check-in: this student was seen and passed liveness on this date.

    Only presence is stored. Absence is derived at report time -- a student is absent for a
    date if their batch has records for that date and they have none. That means a session
    needs no roster and no "finish" step to be correct, several sessions can run in the same
    day without overwriting each other, and a crash mid-session loses nothing already marked.
    """

    __tablename__ = "attendance_records"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    date = db.Column(db.Date, nullable=False, index=True)
    check_in_time = db.Column(db.String(8), nullable=False)  # "HH:MM:SS"

    student = db.relationship("Student", back_populates="attendance_records")

    __table_args__ = (
        # One check-in per student per day; a second sighting is a no-op, not a duplicate row.
        db.UniqueConstraint("student_id", "date", name="uq_attendance_student_date"),
    )
