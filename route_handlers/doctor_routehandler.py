# Doctor Controller - Business logic for doctor operations
from flask import current_app

from repositories.appointment_repository import AppointmentRepository
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from services.email_service import send_appointment_cancellation
from utils.timeutils import clinic_today, is_slot_in_future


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
        notifications = []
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
                notifications.append({
                    "to_email": appt.patient.email,
                    "recipient_name": appt.patient.name,
                    "date": appt.slot.date.isoformat(),
                    "start_time": appt.slot.start_time.strftime("%H:%M"),
                    "end_time": appt.slot.end_time.strftime("%H:%M"),
                })

            for slot in future_slots:
                if slot.status != "blocked":
                    AvailabilityRepository.mark_as_blocked(slot)

            DoctorRepository.deactivate(doctor)
            doctor_name, specialization = doctor.user.name, doctor.specialization
            AppointmentRepository.commit()
        except Exception:
            AppointmentRepository.rollback()
            current_app.logger.exception("Doctor deactivation failed for user %s", user_id)
            return {"error": "Failed to delete account, please try again"}, 500

        for n in notifications:
            try:
                send_appointment_cancellation(
                    doctor_name=doctor_name,
                    doctor_specialization=specialization,
                    cancelled_by="Doctor",
                    **n,
                )
            except Exception:
                current_app.logger.exception("Cancellation email failed")

        return {
            "message": "Account deleted successfully",
            "cancelled_appointments": len(notifications),
        }, 200
