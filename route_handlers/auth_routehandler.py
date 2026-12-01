# Auth Controller - Business logic for authentication
from flask import current_app
from flask_jwt_extended import create_access_token
from repositories.user_repository import UserRepository
from repositories.doctor_repository import DoctorRepository
from utils.security import hash_password, verify_password

INVALID_CREDENTIALS = "Invalid email or password"
WRONG_PORTAL = "This account cannot sign in here"
DEACTIVATED = "This account has been deactivated"
PORTALS = ("patient", "doctor")

# Hash checked when the email is unknown, so response time doesn't reveal whether it exists.
_DUMMY_HASH = hash_password("not-a-real-password")


class AuthController:

    @staticmethod
    def register(name: str, email: str, password: str, role: str, invitation_code: str = None):
        """Legacy endpoint: still accepts `role` until the doctor signup page (task 6.3) ships."""
        if not all([name, email, password, role]):
            return {"error": "All fields are required"}, 400

        if role not in PORTALS:
            return {"error": "Invalid role"}, 400

        if role == "doctor":
            return AuthController.register_doctor(name, email, password, invitation_code)

        return AuthController._create_user(name, email, password, "patient")

    @staticmethod
    def register_doctor(name: str, email: str, password: str, invitation_code: str = None):
        if not all([name, email, password]):
            return {"error": "All fields are required"}, 400

        if not invitation_code:
            return {"error": "Invitation code is required"}, 400

        if invitation_code != current_app.config["DOCTOR_INVITATION_CODE"]:
            return {"error": "Invitation code is invalid"}, 403

        return AuthController._create_user(name, email, password, "doctor")

    @staticmethod
    def _create_user(name: str, email: str, password: str, role: str):
        if UserRepository.email_exists(email):
            return {"error": "User already exists with this email"}, 409

        user = UserRepository.create(
            name=name,
            email=email,
            password_hash=hash_password(password),
            role=role
        )

        if role == "doctor":
            DoctorRepository.create(
                user_id=user.id,
                designation="Dr.",
                specialization="General Practitioner"
            )

        return {"message": "User registered successfully"}, 201

    @staticmethod
    def login(email: str, password: str, portal: str | None = None):
        if not email or not password:
            return {"error": "Email and password are required"}, 400

        # `portal` is optional until task 10.2 (the live frontend doesn't send it yet).
        if portal is not None and portal not in PORTALS:
            return {"error": "Invalid portal"}, 400

        user = UserRepository.get_by_email(email)

        if not user:
            verify_password(_DUMMY_HASH, password)
            return {"error": INVALID_CREDENTIALS}, 401

        if not verify_password(user.password_hash, password):
            return {"error": INVALID_CREDENTIALS}, 401

        if portal is not None and user.role != portal:
            return {"error": WRONG_PORTAL}, 403

        if user.role == "doctor":
            doctor = DoctorRepository.get_by_user_id(user.id)
            if doctor is not None and not doctor.is_active:
                return {"error": DEACTIVATED}, 403

        token = create_access_token(
            identity=str(user.id),
            additional_claims={"role": user.role}
        )

        return {"access_token": token, "role": user.role, "name": user.name}, 200

    @staticmethod
    def get_current_user(user_id: int):
        user = UserRepository.get_by_id(user_id)

        if not user:
            return {"error": "User not found"}, 404

        return {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "role": user.role,
        }, 200
