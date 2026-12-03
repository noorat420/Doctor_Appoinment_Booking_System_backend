# Doctor Controller - the doctor's ONLY capability: read today's schedule.
#
# Doctors can't edit slots, cancel/reschedule, see other dates or change their account;
# the manager does all of that. Keep this controller read-only.
from repositories.appointment_repository import AppointmentRepository
from repositories.doctor_repository import DoctorRepository
from utils.appointment_status import effective_status
from utils.timeutils import clinic_now


class DoctorController:
    @staticmethod
    def get_today_schedule(user_id: int):
        doctor = DoctorRepository.get_by_user_id(user_id)
        if not doctor:
            return {"error": "Doctor profile not found"}, 404
        if not doctor.is_active:
            # Token issued before a manager deactivated the account.
            return {"error": "This account has been deactivated"}, 403

        now = clinic_now()
        today = now.date()  # the clinic's local calendar day, not the server's or UTC
        appointments = AppointmentRepository.get_doctor_day(doctor.id, today)

        return {
            "data": {
                "date": today.isoformat(),
                "doctor": {
                    "name": doctor.user.name,
                    "designation": doctor.designation,
                    "specialization": doctor.specialization,
                },
                "appointments": [
                    {
                        "appointment_id": appt.id,
                        "start_time": appt.slot.start_time.strftime("%H:%M"),
                        "end_time": appt.slot.end_time.strftime("%H:%M"),
                        "patient_name": appt.patient.name,
                        "status": effective_status(appt, now),
                    }
                    for appt in appointments
                ],
            }
        }, 200
