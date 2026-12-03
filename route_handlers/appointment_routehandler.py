# Appointment Controller - booking, cancelling and listing appointments
#
# Lock order (keep identical everywhere to avoid deadlocks):
#   users (patient) -> doctors -> availability_slots -> appointments
# Bookings take the doctor row FOR SHARE, so a manager deactivating the doctor (FOR UPDATE)
# waits for bookings in flight, and no booking can start against a deactivated doctor.
from flask import current_app
from sqlalchemy.exc import IntegrityError

from models.appointment import CANCELLED, COMPLETED, SCHEDULED
from repositories.appointment_repository import AppointmentRepository
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from services.whatsapp_service import PROBLEM_STATUSES, notify_patient
from utils.appointment_status import effective_status, slot_has_ended, slot_has_started
from utils.timeutils import clinic_now, is_slot_in_future
from utils.validation import ValidationError, parse_date, parse_int

MAX_PAGE_SIZE = 100
LIST_STATUSES = (SCHEDULED, COMPLETED, CANCELLED)


def _fmt(t) -> str:
    return t.strftime("%H:%M")


def whatsapp_summary(appt) -> dict | None:
    """What the manager portal needs to flag "patient wasn't messaged — call them"."""
    if appt.whatsapp_status is None:
        return None  # booked before WhatsApp notifications existed
    return {
        "kind": appt.whatsapp_kind,
        "status": appt.whatsapp_status,
        "error_code": appt.whatsapp_error,
        "needs_call": appt.whatsapp_status in PROBLEM_STATUSES,
    }


def _slot_fields(appt) -> dict:
    return {
        "date": appt.slot.date.isoformat(),
        "start_time": _fmt(appt.slot.start_time),
        "end_time": _fmt(appt.slot.end_time),
    }


def manager_appointment_dict(appt, now=None) -> dict:
    doctor = appt.doctor
    return {
        "appointment_id": appt.id,
        "doctor_id": appt.doctor_id,
        "doctor_name": doctor.user.name,
        "doctor_active": doctor.is_active,
        "specialization": doctor.specialization,
        "patient_id": appt.patient_id,
        "patient_name": appt.patient.name,
        "patient_email": appt.patient.email,
        "patient_phone": appt.patient.phone,
        **_slot_fields(appt),
        "status": effective_status(appt, now),
        "booked_by": appt.booked_by,
        "cancelled_by": appt.cancelled_by,
        "cancelled_at": appt.cancelled_at.isoformat() if appt.cancelled_at else None,
        "whatsapp": whatsapp_summary(appt),
    }


class AppointmentController:

    # ---------------- booking (patient for themselves, or manager on their behalf) ----------------
    @staticmethod
    def book(patient_id: int, slot_id, *, booked_by: str):
        if slot_id is None or slot_id == "":
            return {"error": "slot_id is required", "fields": {"slot_id": "This field is required"}}, 400
        slot_id = parse_int(slot_id, "slot_id", min_value=1)
        by_manager = booked_by == "manager"

        try:
            # Serialises this patient's concurrent bookings (same-time double booking check).
            patient = UserRepository.get_by_id_for_update(patient_id)
            if not patient or patient.role != "patient":
                if by_manager:
                    return {"error": "Patient not found", "fields": {"patient_id": "Patient not found"}}, 404
                return {"error": "User not found"}, 404

            # doctor_id never changes, so an unlocked read is enough to find which doctor to lock.
            peek = AvailabilityRepository.get_by_id(slot_id)
            if not peek:
                return {"error": "Slot not found"}, 404

            doctor = DoctorRepository.get_by_id_for_update(peek.doctor_id, shared=True)
            if not doctor or not doctor.is_active:
                if by_manager:
                    return {"error": "This doctor is inactive and can't take bookings"}, 409
                return {"error": "Doctor not found"}, 404  # patients never see inactive doctors

            slot = AvailabilityRepository.get_by_id_for_update(slot_id)
            if slot.status == "booked":
                return {"error": "Slot already booked"}, 409
            if slot.status != "available":
                return {"error": "Slot is not available"}, 409

            if not is_slot_in_future(slot):
                return {"error": "Slot is in the past"}, 400

            if AppointmentRepository.patient_has_overlapping_booking(
                    patient_id, slot.date, slot.start_time, slot.end_time):
                if by_manager:
                    return {"error": "This patient already has an appointment at this time"}, 409
                return {"error": "You already have an appointment at this time"}, 409

            # Cancelled appointments on this slot stay as history; just add a new row.
            appointment = AppointmentRepository.create(
                doctor_id=slot.doctor_id, patient_id=patient_id, slot_id=slot.id, booked_by=booked_by,
            )
            AvailabilityRepository.mark_as_booked(slot)
            AppointmentRepository.commit()

        except IntegrityError:
            # uq_appt_active_slot: an active booking already exists for this slot.
            AppointmentRepository.rollback()
            return {"error": "Slot already booked"}, 409
        except Exception:
            AppointmentRepository.rollback()
            current_app.logger.exception("Booking failed for slot %s", slot_id)
            return {"error": "Booking failed, please try again"}, 500

        # WhatsApp only after a successful commit; never affects the booking.
        whatsapp_status = notify_patient(appointment.id, "confirmation")

        return {
            "message": "Appointment booked successfully",
            "appointment_id": appointment.id,
            # Lets the UI say "sent to your WhatsApp" vs "the clinic will call you".
            "whatsapp_status": whatsapp_status,
        }, 201

    # ---------------- cancelling ----------------
    @staticmethod
    def cancel(appointment_id: int, *, cancelled_by: str, patient_id: int | None = None):
        """cancelled_by='patient': only their own appointment, only before it starts.
        cancelled_by='manager': any appointment that hasn't ended yet."""
        try:
            # Unlocked read to find the slot and check ownership; re-read under lock below.
            appointment = AppointmentRepository.get_by_id(appointment_id)
            if not appointment:
                return {"error": "Appointment not found"}, 404
            if cancelled_by == "patient" and appointment.patient_id != patient_id:
                return {"error": "Access denied"}, 403

            slot = AvailabilityRepository.get_by_id_for_update(appointment.slot_id)
            appointment = AppointmentRepository.get_by_id_for_update(appointment_id)

            if appointment.status == CANCELLED:
                return {"error": "Appointment already cancelled"}, 409
            if appointment.status == COMPLETED or slot_has_ended(slot):
                return {"error": "Appointment already completed"}, 409
            if cancelled_by == "patient" and slot_has_started(slot):
                return {"error": "This appointment has already started and can't be cancelled"}, 400

            AppointmentRepository.cancel(appointment, cancelled_by=cancelled_by)
            # Re-open the slot only while it is still bookable (starts in the future). A slot
            # that has started stays 'booked' as history; a blocked slot stays blocked.
            if slot.status == "booked" and is_slot_in_future(slot):
                AvailabilityRepository.mark_as_available(slot)
            AppointmentRepository.commit()
        except Exception:
            AppointmentRepository.rollback()
            current_app.logger.exception("Cancel failed for appointment %s", appointment_id)
            return {"error": "Cancellation failed, please try again"}, 500

        # Patient is told on WhatsApp. Never blocks the cancel.
        notify_patient(appointment_id, "cancellation")

        return {"message": "Appointment cancelled successfully", "slot_reopened": slot.status == "available"}, 200

    # ---------------- listing ----------------
    @staticmethod
    def get_patient_appointments(patient_id: int):
        now = clinic_now()
        data = [
            {
                "appointment_id": appt.id,
                "doctor_id": appt.doctor_id,
                "doctor_name": appt.doctor.user.name,
                "specialization": appt.doctor.specialization,
                **_slot_fields(appt),
                "status": effective_status(appt, now),
                "cancelled_by": appt.cancelled_by,
                "can_cancel": appt.status == SCHEDULED and not slot_has_started(appt.slot, now),
            }
            for appt in AppointmentRepository.get_by_patient(patient_id)
        ]
        return {"data": data}, 200

    @staticmethod
    def search(args) -> tuple[dict, int]:
        """Manager's master list: GET /manager/appointments?doctor_id=&date=&from=&to=&status=&page=&limit="""
        doctor_id = parse_int(args["doctor_id"], "doctor_id", min_value=1) if args.get("doctor_id") else None
        status = (args.get("status") or "").strip() or None
        if status is not None and status not in LIST_STATUSES:
            raise ValidationError("Invalid status", {"status": "Must be scheduled, completed or cancelled"})

        if args.get("date"):
            from_date = to_date = parse_date(args["date"], "date")
        else:
            from_date = parse_date(args["from"], "from") if args.get("from") else None
            to_date = parse_date(args["to"], "to") if args.get("to") else None
            if from_date and to_date and to_date < from_date:
                raise ValidationError("Invalid date range", {"to": "Must be on or after 'from'"})

        page = parse_int(args.get("page", 1), "page", min_value=1)
        limit = parse_int(args.get("limit", 25), "limit", min_value=1, max_value=MAX_PAGE_SIZE)

        now = clinic_now()
        pagination = AppointmentRepository.search(
            today=now.date(), now_time=now.time().replace(tzinfo=None),
            doctor_id=doctor_id, from_date=from_date, to_date=to_date, status=status,
            page=page, limit=limit,
        )
        return {
            "data": [manager_appointment_dict(a, now) for a in pagination.items],
            "page": page,
            "total_pages": pagination.pages,
            "total": pagination.total,
        }, 200
