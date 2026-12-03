# Patient Controller - Business logic for patient operations
from datetime import timedelta

from repositories.doctor_repository import DoctorRepository
from repositories.availability_repository import AvailabilityRepository
from utils.timeutils import clinic_now
from utils.validation import ValidationError, parse_date

DEFAULT_WINDOW_DAYS = 14
MAX_WINDOW_DAYS = 90
MAX_PAGE_SIZE = 50


def _doctor_summary(doctor) -> dict:
    return {
        "id": doctor.id,
        "name": doctor.user.name,
        "designation": doctor.designation,
        "specialization": doctor.specialization,
    }


class PatientController:
    @staticmethod
    def get_dashboard():
        return {"message": "Welcome Patient"}, 200

    @staticmethod
    def list_doctors(page: int, limit: int, specialization: str | None = None, q: str | None = None):
        page = max(page or 1, 1)
        limit = min(max(limit or 10, 1), MAX_PAGE_SIZE)
        specialization = (specialization or "").strip() or None
        q = (q or "").strip()[:100] or None

        pagination = DoctorRepository.get_all_paginated(page, limit, specialization=specialization, q=q)

        doctors = [_doctor_summary(doctor) for doctor in pagination.items]

        return {
            "data": doctors,
            "page": page,
            "total_pages": pagination.pages,
            "total": pagination.total
        }, 200

    @staticmethod
    def get_doctor(doctor_id: int):
        """One active doctor (for the patient's doctor detail / booking page)."""
        doctor = DoctorRepository.get_active_by_id(doctor_id)
        if not doctor:
            return {"error": "Doctor not found"}, 404
        data = _doctor_summary(doctor)
        data["qualifications"] = doctor.qualifications
        data["about"] = doctor.about
        return {"data": data}, 200

    @staticmethod
    def get_doctor_availability(doctor_id: int, from_str: str | None = None, to_str: str | None = None):
        """Bookable slots only: status 'available' and starting strictly after now (clinic TZ).
        Window defaults to the next 14 days (today inclusive)."""
        if not DoctorRepository.get_active_by_id(doctor_id):
            return {"error": "Doctor not found"}, 404

        now = clinic_now()
        today = now.date()

        from_date = parse_date(from_str, "from") if from_str else today
        from_date = max(from_date, today)  # never return past days
        to_date = (parse_date(to_str, "to") if to_str
                   else from_date + timedelta(days=DEFAULT_WINDOW_DAYS - 1))

        if to_date < from_date:
            raise ValidationError("Invalid date range", {"to": "Must be on or after 'from' (and not in the past)"})
        if (to_date - from_date).days + 1 > MAX_WINDOW_DAYS:
            raise ValidationError("Invalid date range", {"to": f"Range can be at most {MAX_WINDOW_DAYS} days"})

        slots = AvailabilityRepository.get_bookable_slots(
            doctor_id, from_date, to_date, today=today, now_time=now.time().replace(tzinfo=None)
        )

        return {
            "data": [
                {
                    "slot_id": slot.id,
                    "date": slot.date.isoformat(),
                    "start_time": slot.start_time.strftime("%H:%M"),
                    "end_time": slot.end_time.strftime("%H:%M")
                }
                for slot in slots
            ],
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
        }, 200
