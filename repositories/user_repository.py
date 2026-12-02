# User Repository - Database operations for User model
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
    def create(name: str, email: str, password_hash: str, role: str, phone: str | None = None) -> User:
        user = User(
            name=name,
            email=email,
            password_hash=password_hash,
            role=role,
            phone=phone,
        )
        db.session.add(user)
        db.session.commit()
        return user

    @staticmethod
    def email_exists(email: str) -> bool:
        return User.query.filter_by(email=email).first() is not None

    @staticmethod
    def update_phone(user: User, phone: str) -> User:
        user.phone = phone
        db.session.commit()
        return user
