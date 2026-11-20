# Appointment Repository - Database operations for Appointment model
from datetime import date, time

from extensions import db
from models.appointment import Appointment
from models.availability import AvailabilitySlot
from utils.timeutils import utcnow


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
        return Appointment.query.filter_by(slot_id=slot_id, status="booked").first()

    @staticmethod
    def patient_has_overlapping_booking(patient_id: int, slot_date: date,
                                        start_time: time, end_time: time) -> bool:
        """Any active booking of this patient (with any doctor) overlapping the given window."""
        return db.session.query(
            db.session.query(Appointment.id)
            .join(AvailabilitySlot, Appointment.slot_id == AvailabilitySlot.id)
            .filter(
                Appointment.patient_id == patient_id,
                Appointment.status == "booked",
                AvailabilitySlot.date == slot_date,
                AvailabilitySlot.start_time < end_time,
                AvailabilitySlot.end_time > start_time,
            )
            .exists()
        ).scalar()

    @staticmethod
    def get_active_by_slot_ids_for_update(slot_ids: list[int]) -> list[Appointment]:
        if not slot_ids:
            return []
        return (
            db.session.query(Appointment)
            .filter(Appointment.slot_id.in_(slot_ids), Appointment.status == "booked")
            .with_for_update()
            .populate_existing()
            .all()
        )

    @staticmethod
    def get_by_patient(patient_id: int) -> list[Appointment]:
        return (
            Appointment.query
            .filter_by(patient_id=patient_id)
            .order_by(Appointment.created_at.desc())
            .all()
        )

    @staticmethod
    def get_by_doctor(doctor_id: int) -> list[Appointment]:
        return (
            Appointment.query
            .filter_by(doctor_id=doctor_id)
            .order_by(Appointment.created_at.desc())
            .all()
        )

    @staticmethod
    def create(doctor_id: int, patient_id: int, slot_id: int) -> Appointment:
        appointment = Appointment(
            doctor_id=doctor_id,
            patient_id=patient_id,
            slot_id=slot_id,
            status="booked",
        )
        db.session.add(appointment)
        return appointment

    @staticmethod
    def cancel(appointment: Appointment, cancelled_by: str) -> None:
        appointment.status = "cancelled"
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
