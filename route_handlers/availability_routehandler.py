# Availability Controller - legacy single-slot creation (POST /doctor/availability).
# Superseded by POST /doctor/slots/bulk; endpoint removal is task 10.2.
from sqlalchemy.exc import IntegrityError

from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository
from utils.timeutils import clinic_now
from utils.validation import ValidationError, parse_date, parse_time, require


class AvailabilityController:
    @staticmethod
    def create_slot(user_id: int, date_str, start_time_str, end_time_str):
        require({"date": date_str, "start_time": start_time_str, "end_time": end_time_str},
                "date", "start_time", "end_time")
        slot_date = parse_date(date_str, "date")
        start_time = parse_time(start_time_str, "start_time")
        end_time = parse_time(end_time_str, "end_time")

        if start_time >= end_time:
            raise ValidationError("Invalid time range", {"end_time": "Must be after the start time"})
        now = clinic_now()
        if slot_date < now.date():
            raise ValidationError("Invalid date", {"date": "Cannot be in the past"})
        if slot_date == now.date() and start_time <= now.time().replace(tzinfo=None):
            raise ValidationError("Invalid time", {"start_time": "This time has already passed today"})

        doctor = DoctorRepository.get_by_user_id(user_id)
        if not doctor:
            return {"error": "Doctor profile not found"}, 404
        if not doctor.is_active:
            return {"error": "Account is deactivated"}, 403

        try:
            slot = AvailabilityRepository.create(
                doctor_id=doctor.id,
                slot_date=slot_date,
                start_time=start_time,
                end_time=end_time
            )
        except IntegrityError:
            # uq_slot_doctor_date_start
            AvailabilityRepository.rollback()
            return {"error": "A slot already exists at this date and start time"}, 409

        return {
            "message": "Availability slot created successfully",
            "slot_id": slot.id
        }, 201
