# Appointment Controller - Business logic for appointments
#
# Lock order (keep identical everywhere to avoid deadlocks):
#   users (patient) -> availability_slots -> appointments
from flask import current_app
from sqlalchemy.exc import IntegrityError

from repositories.user_repository import UserRepository
from repositories.doctor_repository import DoctorRepository
from repositories.availability_repository import AvailabilityRepository
from repositories.appointment_repository import AppointmentRepository
from services.whatsapp_service import PROBLEM_STATUSES, notify_patient
from utils.timeutils import is_slot_in_future
from utils.validation import parse_int


def _fmt(t) -> str:
    return t.strftime("%H:%M")


def _whatsapp_summary(appt) -> dict | None:
    """What the doctor portal needs to flag "patient wasn't messaged — call them"."""
    if appt.whatsapp_status is None:
        return None  # booked before WhatsApp notifications existed
    return {
        "kind": appt.whatsapp_kind,
        "status": appt.whatsapp_status,
        "error_code": appt.whatsapp_error,
        "needs_call": appt.whatsapp_status in PROBLEM_STATUSES,
    }


class AppointmentController:
    @staticmethod
    def book_appointment(patient_id: int, slot_id):
        if slot_id is None or slot_id == "":
            return {"error": "slot_id is required", "fields": {"slot_id": "This field is required"}}, 400
        slot_id = parse_int(slot_id, "slot_id", min_value=1)

        try:
            # Serialises this patient's concurrent bookings (same-time double booking check).
            patient = UserRepository.get_by_id_for_update(patient_id)
            if not patient:
                return {"error": "User not found"}, 404

            slot = AvailabilityRepository.get_by_id_for_update(slot_id)
            if not slot:
                return {"error": "Slot not found"}, 404

            if not DoctorRepository.get_active_by_id(slot.doctor_id):
                return {"error": "Doctor not found"}, 404

            if slot.status == "booked":
                return {"error": "Slot already booked"}, 409
            if slot.status != "available":
                return {"error": "Slot is not available"}, 409

            if not is_slot_in_future(slot):
                return {"error": "Slot is in the past"}, 400

            if AppointmentRepository.patient_has_overlapping_booking(
                    patient_id, slot.date, slot.start_time, slot.end_time):
                return {"error": "You already have an appointment at this time"}, 409

            # Cancelled appointments on this slot stay as history; just add a new row.
            appointment = AppointmentRepository.create(
                doctor_id=slot.doctor_id,
                patient_id=patient_id,
                slot_id=slot.id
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
            # Lets the patient UI say "sent to your WhatsApp" vs "the clinic will call you".
            "whatsapp_status": whatsapp_status,
        }, 201

    @staticmethod
    def get_patient_appointments(patient_id: int):
        appointments = AppointmentRepository.get_by_patient(patient_id)

        data = [
            {
                "appointment_id": appt.id,
                "doctor_id": appt.doctor_id,
                "doctor_name": appt.doctor.user.name,
                "specialization": appt.doctor.specialization,
                "date": appt.slot.date.isoformat(),
                "start_time": _fmt(appt.slot.start_time),
                "end_time": _fmt(appt.slot.end_time),
                "status": appt.status
            }
            for appt in appointments
        ]

        return {"data": data}, 200

    @staticmethod
    def get_doctor_appointments(user_id: int):
        doctor = DoctorRepository.get_by_user_id(user_id)

        if not doctor:
            return {"error": "Doctor profile not found"}, 404

        appointments = AppointmentRepository.get_by_doctor(doctor.id)

        data = [
            {
                "appointment_id": appt.id,
                "patient_name": appt.patient.name,
                "patient_phone": appt.patient.phone,
                "date": appt.slot.date.isoformat(),
                "start_time": _fmt(appt.slot.start_time),
                "end_time": _fmt(appt.slot.end_time),
                "status": appt.status,
                "cancelled_by": appt.cancelled_by,
                "whatsapp": _whatsapp_summary(appt),
            }
            for appt in appointments
        ]

        return {"data": data}, 200

    @staticmethod
    def cancel_appointment(appointment_id: int, user_id: int, role: str):
        try:
            # Unlocked read to find the slot and check ownership; re-read under lock below.
            appointment = AppointmentRepository.get_by_id(appointment_id)
            if not appointment:
                return {"error": "Appointment not found"}, 404

            if role == "patient":
                if appointment.patient_id != user_id:
                    return {"error": "Access denied"}, 403
            elif role == "doctor":
                doctor = DoctorRepository.get_by_user_id(user_id)
                if not doctor or appointment.doctor_id != doctor.id:
                    return {"error": "Access denied"}, 403
            else:
                return {"error": "Invalid role"}, 403

            slot = AvailabilityRepository.get_by_id_for_update(appointment.slot_id)
            appointment = AppointmentRepository.get_by_id_for_update(appointment_id)

            if appointment.status == "cancelled":
                return {"error": "Appointment already cancelled"}, 409

            AppointmentRepository.cancel(appointment, cancelled_by=role)
            # Re-open only a booked slot that is still upcoming. Past slots stay booked (history);
            # blocked slots (e.g. deactivated doctor) stay blocked.
            if slot.status == "booked" and is_slot_in_future(slot):
                AvailabilityRepository.mark_as_available(slot)
            AppointmentRepository.commit()
        except Exception:
            AppointmentRepository.rollback()
            current_app.logger.exception("Cancel failed for appointment %s", appointment_id)
            return {"error": "Cancellation failed, please try again"}, 500

        # Patient only (doctors see cancellations in the portal). Never blocks the cancel.
        notify_patient(appointment_id, "cancellation")

        return {"message": "Appointment cancelled successfully"}, 200
