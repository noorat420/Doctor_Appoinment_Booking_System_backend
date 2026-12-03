# Doctor model
from extensions import db


class Doctor(db.Model):
    __tablename__ = "doctors"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        unique=True
    )

    designation = db.Column(db.String(50))
    specialization = db.Column(db.String(100))
    # Optional free text shown on the patient's doctor page (set by a manager).
    qualifications = db.Column(db.String(255))  # e.g. "MBBS, MD (Cardiology), FRCS"
    about = db.Column(db.Text)                   # longer description / experience
    # Toggled by a manager. Inactive = hidden from patients, no new bookings, can't sign in.
    # Slots and appointment history are never deleted.
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    user = db.relationship("User", backref="doctor_profile")
    availability_slots = db.relationship("AvailabilitySlot", backref="doctor", lazy=True)
    appointments = db.relationship("Appointment", backref="doctor", lazy=True)
