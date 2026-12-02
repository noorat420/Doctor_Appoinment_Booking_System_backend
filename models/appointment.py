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

    # Last WhatsApp message to the patient about this appointment (services/whatsapp_service.py).
    #   kind:   'confirmation' | 'cancellation'
    #   status: queued | sent | delivered | read            -> on its way / received
    #           failed | no_number | error | not_configured -> patient NOT messaged: clinic should call
    #   NULL status = booked before WhatsApp notifications existed.
    whatsapp_kind = db.Column(db.String(16), nullable=True)
    whatsapp_status = db.Column(db.String(16), nullable=True)
    whatsapp_sid = db.Column(db.String(64), nullable=True, index=True)  # Twilio Message SID
    whatsapp_error = db.Column(db.String(16), nullable=True)            # Twilio error code

    patient = db.relationship("User")
    slot = db.relationship("AvailabilitySlot", back_populates="appointments")
