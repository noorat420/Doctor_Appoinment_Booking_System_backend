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
    # Toggled by a manager. Inactive = hidden from patients, no new bookings, can't sign in.
    # Slots and appointment history are never deleted.
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    user = db.relationship("User", backref="doctor_profile")
    availability_slots = db.relationship("AvailabilitySlot", backref="doctor", lazy=True)
    appointments = db.relationship("Appointment", backref="doctor", lazy=True)
