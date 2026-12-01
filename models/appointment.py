# Appointment model
from extensions import db
from utils.timeutils import utcnow


class Appointment(db.Model):
    __tablename__ = "appointments"
    __table_args__ = (
        # At most one *active* booking per slot; cancelled rows are kept as history.
        db.Index(
            "uq_appt_active_slot", "slot_id", unique=True,
            postgresql_where=db.text("status = 'booked'"),
            sqlite_where=db.text("status = 'booked'"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)

    doctor_id = db.Column(db.Integer, db.ForeignKey("doctors.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    slot_id = db.Column(db.Integer, db.ForeignKey("availability_slots.id"), nullable=False)

    status = db.Column(db.String(20), default="booked")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    cancelled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    cancelled_by = db.Column(db.String(16), nullable=True)  # 'patient' | 'doctor'

    patient = db.relationship("User")
    slot = db.relationship("AvailabilitySlot", back_populates="appointments")
