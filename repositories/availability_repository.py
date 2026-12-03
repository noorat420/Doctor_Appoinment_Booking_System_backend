# Availability Repository - Database operations for AvailabilitySlot model
from datetime import date, time

from sqlalchemy import and_, or_

from extensions import db
from models.appointment import SCHEDULED, Appointment
from models.availability import AvailabilitySlot
from models.user import User


class AvailabilityRepository:
    @staticmethod
    def get_by_id(slot_id: int) -> AvailabilitySlot | None:
        return db.session.get(AvailabilitySlot, slot_id)

    @staticmethod
    def get_by_id_for_update(slot_id: int) -> AvailabilitySlot | None:
        return (
            db.session.query(AvailabilitySlot)
            .filter_by(id=slot_id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    @staticmethod
    def get_bookable_slots(doctor_id: int, from_date: date, to_date: date,
                           today: date, now_time: time) -> list[AvailabilitySlot]:
        """Available slots in [from_date, to_date] that start strictly after now
        (`today` / `now_time` are clinic-local)."""
        return (
            AvailabilitySlot.query
            .filter(
                AvailabilitySlot.doctor_id == doctor_id,
                AvailabilitySlot.status == "available",
                AvailabilitySlot.date >= from_date,
                AvailabilitySlot.date <= to_date,
                or_(
                    AvailabilitySlot.date > today,
                    and_(AvailabilitySlot.date == today, AvailabilitySlot.start_time > now_time),
                ),
            )
            .order_by(AvailabilitySlot.date, AvailabilitySlot.start_time)
            .all()
        )

    @staticmethod
    def get_from_date_for_update(doctor_id: int, from_date: date) -> list[AvailabilitySlot]:
        """Doctor's slots on or after `from_date`, row-locked. Caller filters by exact time."""
        return (
            db.session.query(AvailabilitySlot)
            .filter(AvailabilitySlot.doctor_id == doctor_id, AvailabilitySlot.date >= from_date)
            .order_by(AvailabilitySlot.date, AvailabilitySlot.start_time)
            .with_for_update()
            .populate_existing()
            .all()
        )

    @staticmethod
    def get_in_range(doctor_id: int, from_date: date, to_date: date) -> list[AvailabilitySlot]:
        return (
            AvailabilitySlot.query
            .filter(AvailabilitySlot.doctor_id == doctor_id,
                    AvailabilitySlot.date >= from_date,
                    AvailabilitySlot.date <= to_date)
            .order_by(AvailabilitySlot.date, AvailabilitySlot.start_time)
            .all()
        )

    @staticmethod
    def get_in_range_with_patient(doctor_id: int, from_date: date, to_date: date):
        """[(slot, patient_name | None)] â€” patient of the active booking, if any."""
        return (
            db.session.query(AvailabilitySlot, User.name)
            .outerjoin(Appointment, and_(Appointment.slot_id == AvailabilitySlot.id,
                                         Appointment.status == SCHEDULED))
            .outerjoin(User, User.id == Appointment.patient_id)
            .filter(AvailabilitySlot.doctor_id == doctor_id,
                    AvailabilitySlot.date >= from_date,
                    AvailabilitySlot.date <= to_date)
            .order_by(AvailabilitySlot.date, AvailabilitySlot.start_time)
            .all()
        )

    @staticmethod
    def get_on_date_for_update(doctor_id: int, slot_date: date) -> list[AvailabilitySlot]:
        return (
            db.session.query(AvailabilitySlot)
            .filter_by(doctor_id=doctor_id, date=slot_date)
            .order_by(AvailabilitySlot.start_time)
            .with_for_update()
            .populate_existing()
            .all()
        )

    @staticmethod
    def add_all(doctor_id: int, slots: list[tuple[date, time, time]]) -> None:
        db.session.add_all([
            AvailabilitySlot(doctor_id=doctor_id, date=d, start_time=s, end_time=e,
                             status="available", is_booked=False)
            for d, s, e in slots
        ])

    @staticmethod
    def delete(slot: AvailabilitySlot) -> None:
        db.session.delete(slot)

    @staticmethod
    def create(doctor_id: int, slot_date: date, start_time: time, end_time: time) -> AvailabilitySlot:
        """Single slot, committed (seed data / tests; the API only creates slots in bulk)."""
        slot = AvailabilitySlot(doctor_id=doctor_id, date=slot_date, start_time=start_time,
                                end_time=end_time, status="available", is_booked=False)
        db.session.add(slot)
        db.session.commit()
        return slot

    # `is_booked` is written alongside `status` until task 10.3 drops the column.
    @staticmethod
    def set_status(slot: AvailabilitySlot, status: str) -> None:
        slot.status = status
        slot.is_booked = status == "booked"

    @staticmethod
    def mark_as_booked(slot: AvailabilitySlot) -> None:
        AvailabilityRepository.set_status(slot, "booked")

    @staticmethod
    def mark_as_available(slot: AvailabilitySlot) -> None:
        AvailabilityRepository.set_status(slot, "available")

    @staticmethod
    def mark_as_blocked(slot: AvailabilitySlot) -> None:
        AvailabilityRepository.set_status(slot, "blocked")

    @staticmethod
    def commit():
        db.session.commit()

    @staticmethod
    def flush():
        db.session.flush()

    @staticmethod
    def rollback():
        db.session.rollback()
