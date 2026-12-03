# Auth Controller - Business logic for authentication
#
# Only patients self-register. Doctor accounts are created by a manager
# (ManagerController.create_doctor); manager accounts by `flask create-manager`.
import re

from flask_jwt_extended import create_access_token
from repositories.user_repository import UserRepository
from repositories.doctor_repository import DoctorRepository
from services import password_reset
from utils.security import hash_password, verify_password
from utils.validation import ValidationError, parse_email, parse_phone, parse_str

INVALID_CREDENTIALS = "Invalid email or password"
WRONG_PORTAL = "This account cannot sign in here"
DEACTIVATED = "This account has been deactivated"
PORTALS = ("patient", "doctor", "manager")
MAX_PASSWORD_LEN = 128  # also caps hashing work on login


def validated_signup(name, email, password, phone=None, *, with_phone=False):
    """Same rules as the frontend schemas (schemas/auth.js). Reports every bad field at once.
    Returns (name, email, password) or, with_phone=True (patients), (name, email, password, phone)."""
    fields, values = {}, {}
    parsers = [
        ("name", lambda: parse_str(name, "name", label="Name", min_len=3, max_len=100)),
        ("email", lambda: parse_email(email)),
        ("password", lambda: parse_str(password, "password", label="Password", min_len=6,
                                       max_len=MAX_PASSWORD_LEN, strip=False)),
    ]
    if with_phone:
        parsers.append(("phone", lambda: parse_phone(phone)))
    for key, parse in parsers:
        try:
            values[key] = parse()
        except ValidationError as err:
            fields.update(err.fields)
    if fields:
        raise ValidationError("Please fix the highlighted fields", fields)
    return tuple(values[k] for k, _ in parsers)

# Hash checked when the email is unknown, so response time doesn't reveal whether it exists.
_DUMMY_HASH = hash_password("not-a-real-password")


class AuthController:

    @staticmethod
    def register(name: str, email: str, password: str, phone: str = None, role: str = None):
        """Public sign-up: always creates a patient. `role` is tolerated only as "patient"
        (older clients send it); doctors and managers can't self-register."""
        if role is not None and role != "patient":
            return {"error": "Only patients can sign up here"}, 403

        # Patients: mobile number is required (WhatsApp confirmations / clinic calls).
        name, email, password, phone = validated_signup(name, email, password, phone, with_phone=True)
        if UserRepository.email_exists(email):
            return {"error": "User already exists with this email"}, 409

        UserRepository.create(name=name, email=email, password_hash=hash_password(password),
                              role="patient", phone=phone)
        return {"message": "User registered successfully"}, 201

    @staticmethod
    def login(email: str, password: str, portal: str | None = None):
        missing = {}
        if not isinstance(email, str) or not email.strip():
            missing["email"] = "Email is required"
        if not isinstance(password, str) or not password:
            missing["password"] = "Password is required"
        if missing:
            raise ValidationError("Email and password are required", missing)

        # `portal` is optional until task 10.2 (the live frontend doesn't send it yet).
        if portal is not None and portal not in PORTALS:
            raise ValidationError("Invalid portal", {"portal": "Must be 'patient', 'doctor' or 'manager'"})

        if len(password) > MAX_PASSWORD_LEN:
            # Can't belong to any account (signup caps it); don't spend hashing time on it.
            return {"error": INVALID_CREDENTIALS}, 401

        user = UserRepository.get_by_email(email.strip())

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
            "phone": user.phone,
        }, 200

    # ---------------- forgot password (WhatsApp code, all roles) ----------------
    @staticmethod
    def _reset_target(email, portal):
        if portal is not None and portal not in PORTALS:
            raise ValidationError("Invalid portal", {"portal": "Must be 'patient', 'doctor' or 'manager'"})
        return parse_email(email).strip()

    @staticmethod
    def forgot_password(email, portal=None):
        email = AuthController._reset_target(email, portal)
        password_reset.request_reset(email, portal)
        return {"message": password_reset.GENERIC_SENT}, 200

    @staticmethod
    def reset_password(email, code, password, portal=None):
        errors = {}
        try:
            email = AuthController._reset_target(email, portal)
        except ValidationError as err:
            errors.update(err.fields)
        if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code.strip()):
            errors["code"] = "Enter the 6-digit code"
        try:
            password = parse_str(password, "password", label="Password", min_len=6,
                                 max_len=MAX_PASSWORD_LEN, strip=False)
        except ValidationError as err:
            errors.update(err.fields)
        if errors:
            raise ValidationError("Please fix the highlighted fields", errors)
        return password_reset.reset_password(email, portal, code.strip(), password)

    @staticmethod
    def update_phone(user_id: int, phone):
        """Patient sets/changes their mobile (WhatsApp) number."""
        phone = parse_phone(phone)
        user = UserRepository.get_by_id(user_id)
        if not user:
            return {"error": "User not found"}, 404
        UserRepository.update_phone(user, phone)
        return {"message": "Mobile number updated", "phone": phone}, 200
