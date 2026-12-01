# Doctor Repository - Database operations for Doctor model
from sqlalchemy import func, or_

from extensions import db
from models.user import User
from models.doctor import Doctor


class DoctorRepository:
    @staticmethod
    def get_by_id(doctor_id: int) -> Doctor | None:
        return db.session.get(Doctor, doctor_id)

    @staticmethod
    def get_by_user_id(user_id: int) -> Doctor | None:
        return Doctor.query.filter_by(user_id=user_id).first()

    @staticmethod
    def create(user_id: int, designation: str = None, specialization: str = None) -> Doctor:
        doctor = Doctor(
            user_id=user_id,
            designation=designation,
            specialization=specialization
        )
        db.session.add(doctor)
        db.session.commit()
        return doctor

    @staticmethod
    def get_by_user_id_for_update(user_id: int) -> Doctor | None:
        """Locks the doctor row: serialises one doctor's slot changes and deactivation."""
        return (
            db.session.query(Doctor)
            .filter_by(user_id=user_id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    @staticmethod
    def get_active_by_id(doctor_id: int) -> Doctor | None:
        return Doctor.query.filter_by(id=doctor_id, is_active=True).first()

    @staticmethod
    def get_all_paginated(page: int, limit: int, specialization: str | None = None,
                          q: str | None = None):
        query = Doctor.query.join(User).filter(Doctor.is_active.is_(True))
        if specialization:
            query = query.filter(func.lower(Doctor.specialization) == specialization.lower())
        if q:
            pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.filter(or_(
                User.name.ilike(pattern, escape="\\"),
                Doctor.specialization.ilike(pattern, escape="\\"),
            ))
        return query.order_by(Doctor.id).paginate(page=page, per_page=limit, error_out=False)

    @staticmethod
    def deactivate(doctor: Doctor) -> None:
        doctor.is_active = False

    @staticmethod
    def create_or_update(user_id: int, designation: str = None, specialization: str = None) -> Doctor:
        doctor = Doctor.query.filter_by(user_id=user_id).first()
        if not doctor:
            doctor = Doctor(
                user_id=user_id,
                designation=designation,
                specialization=specialization
            )
            db.session.add(doctor)
        else:
            if designation is not None:
                doctor.designation = designation
            if specialization is not None:
                doctor.specialization = specialization
        db.session.commit()
        return doctor