# Availability model
from extensions import db
from utils.timeutils import utcnow

SLOT_STATUSES = ("available", "booked", "blocked")


class AvailabilitySlot(db.Model):
    __tablename__ = "availability_slots"
    __table_args__ = (
        db.UniqueConstraint("doctor_id", "date", "start_time", name="uq_slot_doctor_date_start"),
        db.CheckConstraint("end_time > start_time", name="ck_slot_end_after_start"),
        db.CheckConstraint("status IN ('available', 'booked', 'blocked')", name="ck_slot_status"),
        db.Index("ix_slot_doctor_date", "doctor_id", "date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(
        db.Integer,
        db.ForeignKey("doctors.id"),
        nullable=False
    )

    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)

    status = db.Column(db.String(16), nullable=False, default="available", server_default="available")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow,
                           server_default=db.func.current_timestamp())

    # Legacy flag, kept in sync with `status` until task 10.3 drops it. Read `status` instead.
    is_booked = db.Column(db.Boolean, default=False)

    appointments = db.relationship("Appointment", back_populates="slot", lazy=True)
