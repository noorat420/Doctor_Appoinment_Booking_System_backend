# Appointment model
from extensions import db
from utils.timeutils import utcnow

# Stored lifecycle. 'completed' is written by `flask complete-appointments`; until then a
# 'scheduled' appointment whose slot has ended is *reported* as completed (see
# utils/appointment_status.py), so the API is always right even if the job hasn't run.
SCHEDULED = "scheduled"
CANCELLED = "cancelled"
COMPLETED = "completed"
APPOINTMENT_STATUSES = (SCHEDULED, CANCELLED, COMPLETED)

# Who cancelled / booked. 'doctor' only appears on history from before the Manager role
# (doctors can no longer cancel).
CANCELLED_BY = ("patient", "manager", "doctor")
BOOKED_BY = ("patient", "manager")


class Appointment(db.Model):
    __tablename__ = "appointments"
    __table_args__ = (
        # At most one *active* booking per slot; cancelled/completed rows are kept as history.
        db.Index(
            "uq_appt_active_slot", "slot_id", unique=True,
            postgresql_where=db.text("status = 'scheduled'"),
            sqlite_where=db.text("status = 'scheduled'"),
        ),
        db.CheckConstraint("status IN ('scheduled', 'cancelled', 'completed')", name="ck_appt_status"),
        db.CheckConstraint("cancelled_by IS NULL OR cancelled_by IN ('patient', 'manager', 'doctor')",
                           name="ck_appt_cancelled_by"),
        db.CheckConstraint("booked_by IS NULL OR booked_by IN ('patient', 'manager')",
                           name="ck_appt_booked_by"),
    )

    id = db.Column(db.Integer, primary_key=True)

    doctor_id = db.Column(db.Integer, db.ForeignKey("doctors.id"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    slot_id = db.Column(db.Integer, db.ForeignKey("availability_slots.id"), nullable=False)

    status = db.Column(db.String(20), nullable=False, default=SCHEDULED, server_default=SCHEDULED)
    booked_by = db.Column(db.String(16), nullable=True)  # NULL = booked before the Manager role
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    cancelled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    cancelled_by = db.Column(db.String(16), nullable=True)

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
