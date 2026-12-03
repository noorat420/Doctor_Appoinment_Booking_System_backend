# Doctor Controller - read-only access to the doctor's own schedule.
#
# Doctors can see today and the next SCHEDULE_HORIZON_DAYS days, but can't edit slots,
# cancel/reschedule or change their account; the manager does all of that. Keep this
# controller read-only.
from datetime import timedelta

from repositories.appointment_repository import AppointmentRepository
from repositories.doctor_repository import DoctorRepository
from utils.appointment_status import effective_status
from utils.timeutils import clinic_now
from utils.validation import ValidationError, parse_date

SCHEDULE_HORIZON_DAYS = 30  # today + 30 days ahead


def _active_doctor(user_id: int):
    """(doctor, None) or (None, error response)."""
    doctor = DoctorRepository.get_by_user_id(user_id)
    if not doctor:
        return None, ({"error": "Doctor profile not found"}, 404)
    if not doctor.is_active:
        # Token issued before a manager deactivated the account.
        return None, ({"error": "This account has been deactivated"}, 403)
    return doctor, None


def _day_payload(doctor, day, now) -> dict:
    appointments = AppointmentRepository.get_doctor_day(doctor.id, day)
    return {
        "date": day.isoformat(),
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


class DoctorController:
    @staticmethod
    def get_today_schedule(user_id: int):
        doctor, error = _active_doctor(user_id)
        if error:
            return error
        now = clinic_now()
        # the clinic's local calendar day, not the server's or UTC
        return {"data": _day_payload(doctor, now.date(), now)}, 200

    @staticmethod
    def get_schedule(user_id: int, date_str: str | None = None):
        """One day's appointments (default: today), plus per-day booking counts for the
        whole window today..today+SCHEDULE_HORIZON_DAYS so the UI can mark busy days."""
        doctor, error = _active_doctor(user_id)
        if error:
            return error

        now = clinic_now()
        today = now.date()
        last = today + timedelta(days=SCHEDULE_HORIZON_DAYS)
        day = parse_date(date_str, "date") if date_str else today
        if not today <= day <= last:
            raise ValidationError(
                "Invalid date",
                {"date": f"Must be between today and {SCHEDULE_HORIZON_DAYS} days ahead"},
            )

        counts = AppointmentRepository.count_doctor_days(doctor.id, today, last)
        data = _day_payload(doctor, day, now)
        data["today"] = today.isoformat()
        data["days"] = [
            {"date": d.isoformat(), "count": counts.get(d, 0)}
            for d in (today + timedelta(days=i) for i in range(SCHEDULE_HORIZON_DAYS + 1))
        ]
        return {"data": data}, 200
