# Slot Controller - manager-side slot management for any doctor
# (bulk generate, weekly matrix, toggle, block day, delete).
#
# Lock order: doctors -> availability_slots -> appointments (same as booking, which takes
# users -> doctors (shared) -> slots). The exclusive doctor lock serialises all slot changes
# for one doctor, so two bulk runs can't interleave.
#
# Slots can be managed for inactive doctors too (e.g. preparing a schedule before
# re-activation); bookings are what an inactive doctor rejects.
from collections import defaultdict
from datetime import timedelta

from flask import current_app
from sqlalchemy.exc import IntegrityError

from repositories.appointment_repository import AppointmentRepository
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository
from services import slot_generator
from utils.timeutils import clinic_now, clinic_today, is_slot_in_future
from utils.validation import ValidationError, parse_date, parse_int, parse_time, require

DEFAULT_WEEKDAYS = [0, 1, 2, 3, 4]  # Mon–Fri
TOGGLE_STATUSES = ("available", "blocked")
DOCTOR_NOT_FOUND = ({"error": "Doctor not found"}, 404)
SLOT_NOT_FOUND = ({"error": "Slot not found"}, 404)


def _slot_dict(slot, patient_name: str | None = None) -> dict:
    data = {
        "slot_id": slot.id,
        "date": slot.date.isoformat(),
        "start_time": slot.start_time.strftime("%H:%M"),
        "end_time": slot.end_time.strftime("%H:%M"),
        "status": slot.status,
    }
    if patient_name and slot.status == "booked":
        data["patient_name"] = patient_name
    return data


def _optional_time(data: dict, field: str):
    value = data.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return parse_time(value, field)


def _lock_slot(slot_id: int):
    """(slot, None) with its doctor row then the slot row locked, or (None, error)."""
    peek = AvailabilityRepository.get_by_id(slot_id)  # doctor_id is immutable
    if not peek:
        return None, SLOT_NOT_FOUND
    DoctorRepository.get_by_id_for_update(peek.doctor_id)
    slot = AvailabilityRepository.get_by_id_for_update(slot_id)
    if not slot:
        return None, SLOT_NOT_FOUND
    return slot, None


class SlotController:

    @staticmethod
    def bulk_create(doctor_id: int, data: dict):
        """Idempotent: generated slots overlapping any existing slot of this doctor are
        skipped (counted in `skipped`), never duplicated and never an error."""
        require(data, "start_date", "end_date", "start_time", "end_time", "interval_minutes")
        weekdays = data.get("weekdays", DEFAULT_WEEKDAYS)
        if not isinstance(weekdays, list):
            raise ValidationError("Invalid slot settings", {"weekdays": "Must be a list of numbers 0–6"})

        start_date = parse_date(data["start_date"], "start_date")
        end_date = parse_date(data["end_date"], "end_date")
        start_time = parse_time(data["start_time"], "start_time")
        end_time = parse_time(data["end_time"], "end_time")
        interval = parse_int(data["interval_minutes"], "interval_minutes")
        break_start = _optional_time(data, "break_start")
        break_end = _optional_time(data, "break_end")

        # Server generates the slots itself; never trusts a client-sent list.
        generated = slot_generator.generate(
            start_date, end_date, weekdays, start_time, end_time, interval,
            break_start, break_end, now=clinic_now(),
        )
        if not generated:
            raise ValidationError("These settings produce no future slots",
                                  {"weekdays": "No selected weekday falls in this range"})

        try:
            doctor = DoctorRepository.get_by_id_for_update(doctor_id)
            if not doctor:
                return DOCTOR_NOT_FOUND

            existing = defaultdict(list)
            for s in AvailabilityRepository.get_in_range(doctor.id, start_date, end_date):
                existing[s.date].append((s.start_time, s.end_time))

            new_slots = [
                (d, s, e) for d, s, e in generated
                if not any(s < ex_end and e > ex_start for ex_start, ex_end in existing[d])
            ]
            AvailabilityRepository.add_all(doctor.id, new_slots)
            AvailabilityRepository.commit()
        except IntegrityError:
            AvailabilityRepository.rollback()
            return {"error": "Slots changed while saving, please try again"}, 409
        except Exception:
            AvailabilityRepository.rollback()
            current_app.logger.exception("Bulk slot creation failed for doctor %s", doctor_id)
            return {"error": "Could not create slots, please try again"}, 500

        return {
            "message": f"Created {len(new_slots)} slots",
            "created": len(new_slots),
            "skipped": len(generated) - len(new_slots),
            "data": {"from": start_date.isoformat(), "to": end_date.isoformat()},
        }, 201

    @staticmethod
    def get_week(doctor_id: int, week_start_str: str | None):
        doctor = DoctorRepository.get_by_id(doctor_id)
        if not doctor:
            return DOCTOR_NOT_FOUND

        if week_start_str:
            week_start = parse_date(week_start_str, "week_start")
        else:
            today = clinic_today()
            week_start = today - timedelta(days=today.weekday())  # this week's Monday
        week_end = week_start + timedelta(days=6)

        rows = AvailabilityRepository.get_in_range_with_patient(doctor.id, week_start, week_end)
        return {
            "data": [_slot_dict(slot, patient_name) for slot, patient_name in rows],
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
        }, 200

    @staticmethod
    def update_status(slot_id: int, data: dict):
        require(data, "status")
        status = data["status"]
        if status not in TOGGLE_STATUSES:
            raise ValidationError("Invalid status", {"status": "Must be 'available' or 'blocked'"})

        try:
            slot, error = _lock_slot(slot_id)
            if error:
                return error
            if slot.status == "booked":
                return {"error": "Slot is booked; cancel the appointment first"}, 409
            if not is_slot_in_future(slot):
                return {"error": "Slot is in the past"}, 400

            if slot.status != status:
                AvailabilityRepository.set_status(slot, status)
            AvailabilityRepository.commit()
        except Exception:
            AvailabilityRepository.rollback()
            current_app.logger.exception("Slot status update failed for slot %s", slot_id)
            return {"error": "Could not update slot, please try again"}, 500

        return {"data": _slot_dict(slot)}, 200

    @staticmethod
    def block_day(doctor_id: int, data: dict):
        require(data, "date")
        day = parse_date(data["date"], "date")
        if day < clinic_today():
            raise ValidationError("Invalid date", {"date": "Cannot be in the past"})

        blocked = skipped_booked = 0
        try:
            doctor = DoctorRepository.get_by_id_for_update(doctor_id)
            if not doctor:
                return DOCTOR_NOT_FOUND

            for slot in AvailabilityRepository.get_on_date_for_update(doctor.id, day):
                if slot.status == "booked":
                    skipped_booked += 1
                elif slot.status == "available" and is_slot_in_future(slot):
                    AvailabilityRepository.mark_as_blocked(slot)
                    blocked += 1
            AvailabilityRepository.commit()
        except Exception:
            AvailabilityRepository.rollback()
            current_app.logger.exception("Block day failed for doctor %s", doctor_id)
            return {"error": "Could not block the day, please try again"}, 500

        return {"blocked": blocked, "skipped_booked": skipped_booked, "date": day.isoformat()}, 200

    @staticmethod
    def delete_slot(slot_id: int):
        try:
            slot, error = _lock_slot(slot_id)
            if error:
                return error
            if AppointmentRepository.exists_for_slot(slot.id):
                return {"error": "Slot has appointment history and can't be deleted; block it instead"}, 409

            AvailabilityRepository.delete(slot)
            AvailabilityRepository.commit()
        except Exception:
            AvailabilityRepository.rollback()
            current_app.logger.exception("Slot delete failed for slot %s", slot_id)
            return {"error": "Could not delete slot, please try again"}, 500

        return {"message": "Slot deleted"}, 200
