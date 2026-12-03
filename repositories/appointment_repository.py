# Appointment Repository - Database operations for Appointment model
from datetime import date, time

from sqlalchemy import and_, func, not_, or_

from extensions import db
from models.appointment import CANCELLED, COMPLETED, SCHEDULED, Appointment
from models.availability import AvailabilitySlot
from models.doctor import Doctor
from models.user import User
from utils.timeutils import utcnow


def _slot_ended(today: date, now_time: time):
    """SQL: the appointment's slot has ended (clinic-local `today` / `now_time`)."""
    return or_(
        AvailabilitySlot.date < today,
        and_(AvailabilitySlot.date == today, AvailabilitySlot.end_time <= now_time),
    )


class AppointmentRepository:
    @staticmethod
    def get_by_id(appointment_id: int) -> Appointment | None:
        return db.session.get(Appointment, appointment_id)

    @staticmethod
    def get_by_id_for_update(appointment_id: int) -> Appointment | None:
        return (
            db.session.query(Appointment)
            .filter_by(id=appointment_id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    @staticmethod
    def exists_for_slot(slot_id: int) -> bool:
        """True if the slot has ever had an appointment (any status)."""
        return db.session.query(
            db.session.query(Appointment.id).filter_by(slot_id=slot_id).exists()
        ).scalar()

    @staticmethod
    def get_active_by_slot_id(slot_id: int) -> Appointment | None:
        return Appointment.query.filter_by(slot_id=slot_id, status=SCHEDULED).first()

    @staticmethod
    def patient_has_overlapping_booking(patient_id: int, slot_date: date,
                                        start_time: time, end_time: time) -> bool:
        """Any active booking of this patient (with any doctor) overlapping the given window."""
        return db.session.query(
            db.session.query(Appointment.id)
            .join(AvailabilitySlot, Appointment.slot_id == AvailabilitySlot.id)
            .filter(
                Appointment.patient_id == patient_id,
                Appointment.status == SCHEDULED,
                AvailabilitySlot.date == slot_date,
                AvailabilitySlot.start_time < end_time,
                AvailabilitySlot.end_time > start_time,
            )
            .exists()
        ).scalar()

    @staticmethod
    def get_by_patient(patient_id: int) -> list[Appointment]:
        return (
            Appointment.query
            .join(AvailabilitySlot, Appointment.slot_id == AvailabilitySlot.id)
            .filter(Appointment.patient_id == patient_id)
            .order_by(AvailabilitySlot.date.desc(), AvailabilitySlot.start_time.desc())
            .all()
        )

    @staticmethod
    def get_doctor_day(doctor_id: int, day: date) -> list[Appointment]:
        """Doctor's non-cancelled appointments on `day`, earliest first."""
        return (
            Appointment.query
            .join(AvailabilitySlot, Appointment.slot_id == AvailabilitySlot.id)
            .filter(
                Appointment.doctor_id == doctor_id,
                Appointment.status != CANCELLED,
                AvailabilitySlot.date == day,
            )
            .order_by(AvailabilitySlot.start_time, Appointment.id)
            .all()
        )

    @staticmethod
    def count_doctor_days(doctor_id: int, from_date: date, to_date: date) -> dict[date, int]:
        """Non-cancelled appointment count per day in [from_date, to_date] (days with none omitted)."""
        rows = (
            db.session.query(AvailabilitySlot.date, func.count(Appointment.id))
            .join(Appointment, Appointment.slot_id == AvailabilitySlot.id)
            .filter(
                Appointment.doctor_id == doctor_id,
                Appointment.status != CANCELLED,
                AvailabilitySlot.date >= from_date,
                AvailabilitySlot.date <= to_date,
            )
            .group_by(AvailabilitySlot.date)
            .all()
        )
        return {day: count for day, count in rows}

    @staticmethod
    def search(*, today: date, now_time: time, doctor_id: int | None = None,
               from_date: date | None = None, to_date: date | None = None,
               status: str | None = None, page: int = 1, limit: int = 25):
        """Manager's master list. `status` is the *reported* status (see
        utils/appointment_status.py): 'scheduled' = not ended yet, 'completed' = stored
        completed or ended while scheduled, 'cancelled'."""
        query = (
            Appointment.query
            .join(AvailabilitySlot, Appointment.slot_id == AvailabilitySlot.id)
            .join(Doctor, Appointment.doctor_id == Doctor.id)
            .join(User, Appointment.patient_id == User.id)
        )
        if doctor_id is not None:
            query = query.filter(Appointment.doctor_id == doctor_id)
        if from_date is not None:
            query = query.filter(AvailabilitySlot.date >= from_date)
        if to_date is not None:
            query = query.filter(AvailabilitySlot.date <= to_date)

        ended = _slot_ended(today, now_time)
        if status == SCHEDULED:
            query = query.filter(Appointment.status == SCHEDULED, not_(ended))
        elif status == COMPLETED:
            query = query.filter(or_(Appointment.status == COMPLETED,
                                     and_(Appointment.status == SCHEDULED, ended)))
        elif status == CANCELLED:
            query = query.filter(Appointment.status == CANCELLED)

        return (
            query.order_by(AvailabilitySlot.date, AvailabilitySlot.start_time, Appointment.id)
            .paginate(page=page, per_page=limit, error_out=False)
        )

    @staticmethod
    def count_upcoming_for_doctor(doctor_id: int, today: date, now_time: time) -> int:
        return (
            Appointment.query
            .join(AvailabilitySlot, Appointment.slot_id == AvailabilitySlot.id)
            .filter(Appointment.doctor_id == doctor_id, Appointment.status == SCHEDULED,
                    not_(_slot_ended(today, now_time)))
            .count()
        )

    @staticmethod
    def complete_ended(today: date, now_time: time) -> int:
        """Persist 'completed' on every scheduled appointment whose slot has ended."""
        ended_slot_ids = (
            db.session.query(AvailabilitySlot.id).filter(_slot_ended(today, now_time))
        )
        return (
            Appointment.query
            .filter(Appointment.status == SCHEDULED, Appointment.slot_id.in_(ended_slot_ids))
            .update({Appointment.status: COMPLETED}, synchronize_session=False)
        )

    @staticmethod
    def create(doctor_id: int, patient_id: int, slot_id: int, booked_by: str) -> Appointment:
        appointment = Appointment(
            doctor_id=doctor_id,
            patient_id=patient_id,
            slot_id=slot_id,
            status=SCHEDULED,
            booked_by=booked_by,
        )
        db.session.add(appointment)
        return appointment

    @staticmethod
    def cancel(appointment: Appointment, cancelled_by: str) -> None:
        appointment.status = CANCELLED
        appointment.cancelled_at = utcnow()
        appointment.cancelled_by = cancelled_by

    @staticmethod
    def commit():
        db.session.commit()

    @staticmethod
    def rollback():
        db.session.rollback()

    @staticmethod
    def flush():
        db.session.flush()
