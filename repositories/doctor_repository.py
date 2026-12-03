# Doctor Repository - Database operations for Doctor model
from sqlalchemy import func, or_

from extensions import db
from models.user import User
from models.doctor import Doctor


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class DoctorRepository:
    @staticmethod
    def get_by_id(doctor_id: int) -> Doctor | None:
        return db.session.get(Doctor, doctor_id)

    @staticmethod
    def get_by_user_id(user_id: int) -> Doctor | None:
        return Doctor.query.filter_by(user_id=user_id).first()

    @staticmethod
    def add(user_id: int, designation: str, specialization: str) -> Doctor:
        """Stage a new doctor profile; the caller commits."""
        doctor = Doctor(user_id=user_id, designation=designation, specialization=specialization,
                        is_active=True)
        db.session.add(doctor)
        db.session.flush()
        return doctor

    @staticmethod
    def create(user_id: int, designation: str = None, specialization: str = None) -> Doctor:
        doctor = DoctorRepository.add(user_id, designation, specialization)
        db.session.commit()
        return doctor

    @staticmethod
    def get_by_id_for_update(doctor_id: int, *, shared: bool = False) -> Doctor | None:
        """Locks the doctor row.

        Exclusive (default): serialises one doctor's slot changes and (de)activation.
        shared=True (FOR SHARE): taken by bookings, so a booking in flight finishes before a
        deactivation commits, and none can start after it — while bookings for the same
        doctor still run in parallel.
        Lock order everywhere: users (patient) -> doctors -> availability_slots -> appointments.
        """
        return (
            db.session.query(Doctor)
            .filter_by(id=doctor_id)
            .with_for_update(read=shared)
            .populate_existing()
            .one_or_none()
        )

    @staticmethod
    def get_active_by_id(doctor_id: int) -> Doctor | None:
        return Doctor.query.filter_by(id=doctor_id, is_active=True).first()

    @staticmethod
    def get_all_paginated(page: int, limit: int, specialization: str | None = None,
                          q: str | None = None):
        """Patient browsing: active doctors only."""
        query = Doctor.query.join(User).filter(Doctor.is_active.is_(True))
        if specialization:
            query = query.filter(func.lower(Doctor.specialization) == specialization.lower())
        if q:
            pattern = _like(q)
            query = query.filter(or_(
                User.name.ilike(pattern, escape="\\"),
                Doctor.specialization.ilike(pattern, escape="\\"),
            ))
        return query.order_by(Doctor.id).paginate(page=page, per_page=limit, error_out=False)

    @staticmethod
    def list_all(q: str | None = None, active: bool | None = None) -> list[Doctor]:
        """Manager view: active and inactive doctors."""
        query = Doctor.query.join(User)
        if active is not None:
            query = query.filter(Doctor.is_active.is_(active))
        if q:
            pattern = _like(q)
            query = query.filter(or_(
                User.name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                Doctor.specialization.ilike(pattern, escape="\\"),
            ))
        return query.order_by(func.lower(User.name), Doctor.id).all()

    @staticmethod
    def set_active(doctor: Doctor, active: bool) -> None:
        doctor.is_active = active
