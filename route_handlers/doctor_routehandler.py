# Doctor Controller - Business logic for doctor operations
from flask import current_app

from repositories.appointment_repository import AppointmentRepository
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from services.whatsapp_service import notify_patient
from utils.catalog import DESIGNATIONS, SPECIALIZATIONS
from utils.timeutils import clinic_today, is_slot_in_future
from utils.validation import ValidationError, parse_choice


class DoctorController:
    @staticmethod
    def get_dashboard():
        return {"message": "Welcome Doctor"}, 200

    @staticmethod
    def get_profile(user_id: int):
        user = UserRepository.get_by_id(user_id)
        if not user:
            return {"error": "User not found"}, 404

        doctor = DoctorRepository.get_by_user_id(user_id)

        return {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "designation": doctor.designation if doctor else None,
            "specialization": doctor.specialization if doctor else None
        }, 200

    @staticmethod
    def update_profile(user_id: int, designation: str = None, specialization: str = None):
        fields = {}
        for field, value, choices, label in (
            ("designation", designation, DESIGNATIONS, "designation"),
            ("specialization", specialization, SPECIALIZATIONS, "specialization"),
        ):
            try:
                parse_choice(value, field, choices, label=label)
            except ValidationError as err:
                fields.update(err.fields)
        if fields:
            raise ValidationError("Please fix the highlighted fields", fields)
        designation, specialization = designation.strip(), specialization.strip()

        doctor = DoctorRepository.create_or_update(
            user_id=user_id,
            designation=designation,
            specialization=specialization
        )
        return {
            "message": "Profile updated successfully",
            "designation": doctor.designation,
            "specialization": doctor.specialization
        }, 200

    @staticmethod
    def delete_account(user_id: int):
        """Soft-deactivate: hide the doctor, block future slots, cancel future bookings.
        The user row, past slots and all appointment history are kept."""
        cancelled_ids = []
        try:
            # Lock order: doctor -> slots -> appointments (same as SlotController).
            doctor = DoctorRepository.get_by_user_id_for_update(user_id)
            if not doctor:
                return {"error": "Doctor profile not found"}, 404
            if not doctor.is_active:
                return {"error": "Account is already deactivated"}, 409

            future_slots = [
                s for s in AvailabilityRepository.get_from_date_for_update(doctor.id, clinic_today())
                if is_slot_in_future(s)
            ]
            active_appts = AppointmentRepository.get_active_by_slot_ids_for_update(
                [s.id for s in future_slots]
            )

            for appt in active_appts:
                AppointmentRepository.cancel(appt, cancelled_by="doctor")
                cancelled_ids.append(appt.id)

            for slot in future_slots:
                if slot.status != "blocked":
                    AvailabilityRepository.mark_as_blocked(slot)

            DoctorRepository.deactivate(doctor)
            AppointmentRepository.commit()
        except Exception:
            AppointmentRepository.rollback()
            current_app.logger.exception("Doctor deactivation failed for user %s", user_id)
            return {"error": "Failed to delete account, please try again"}, 500

        # Tell each affected patient on WhatsApp (never blocks; failures are flagged per appointment).
        for appt_id in cancelled_ids:
            notify_patient(appt_id, "cancellation")

        return {
            "message": "Account deleted successfully",
            "cancelled_appointments": len(cancelled_ids),
        }, 200
