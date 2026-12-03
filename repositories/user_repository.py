# User Repository - Database operations for User model
from sqlalchemy import func, or_

from extensions import db
from models.user import User


class UserRepository:
    @staticmethod
    def get_by_id(user_id: int) -> User | None:
        return db.session.get(User, user_id)

    @staticmethod
    def get_by_id_for_update(user_id: int) -> User | None:
        # populate_existing: refresh an already-loaded object with the locked row's values.
        return (
            db.session.query(User)
            .filter_by(id=user_id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    @staticmethod
    def get_by_email(email: str) -> User | None:
        return User.query.filter_by(email=email).first()

    @staticmethod
    def add(name: str, email: str, password_hash: str, role: str, phone: str | None = None) -> User:
        """Stage a new user (flushed, so `id` is set); the caller commits."""
        user = User(name=name, email=email, password_hash=password_hash, role=role, phone=phone)
        db.session.add(user)
        db.session.flush()
        return user

    @staticmethod
    def create(name: str, email: str, password_hash: str, role: str, phone: str | None = None) -> User:
        user = UserRepository.add(name, email, password_hash, role, phone)
        db.session.commit()
        return user

    @staticmethod
    def email_exists(email: str, exclude_user_id: int | None = None) -> bool:
        query = User.query.filter(User.email == email)
        if exclude_user_id is not None:
            query = query.filter(User.id != exclude_user_id)
        return query.first() is not None

    @staticmethod
    def search_patients(q: str | None, limit: int = 20) -> list[User]:
        query = User.query.filter(User.role == "patient")
        if q:
            pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.filter(or_(
                User.name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                User.phone.ilike(pattern, escape="\\"),
            ))
        return query.order_by(func.lower(User.name), User.id).limit(limit).all()

    @staticmethod
    def update_phone(user: User, phone: str) -> User:
        user.phone = phone
        db.session.commit()
        return user
