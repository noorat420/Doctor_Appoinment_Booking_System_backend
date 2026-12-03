# Manager Controller - doctor profile management and patient lookup.
# Slots: SlotController (doctor_id from the URL). Appointments: AppointmentController.
from flask import current_app
from sqlalchemy.exc import IntegrityError

from extensions import db
from repositories.appointment_repository import AppointmentRepository
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from route_handlers.auth_routehandler import MAX_PASSWORD_LEN, validated_signup
from utils.catalog import DESIGNATIONS, SPECIALIZATIONS
from utils.security import hash_password
from utils.timeutils import clinic_now
from utils.validation import ValidationError, parse_choice, parse_email, parse_phone, parse_str

DOCTOR_NOT_FOUND = ({"error": "Doctor not found"}, 404)
EMAIL_TAKEN = ({"error": "User already exists with this email",
                "fields": {"email": "An account with this email already exists"}}, 409)


def doctor_dict(doctor, upcoming: int | None = None) -> dict:
    data = {
        "id": doctor.id,
        "user_id": doctor.user_id,
        "name": doctor.user.name,
        "email": doctor.user.email,
        "phone": doctor.user.phone,
        "designation": doctor.designation,
        "specialization": doctor.specialization,
        "qualifications": doctor.qualifications,
        "about": doctor.about,
        "is_active": doctor.is_active,
    }
    if upcoming is not None:
        data["upcoming_appointments"] = upcoming
    return data


def _upcoming(doctor_id: int) -> int:
    now = clinic_now()
    return AppointmentRepository.count_upcoming_for_doctor(doctor_id, now.date(),
                                                           now.time().replace(tzinfo=None))


OPTIONAL_TEXT = (  # (field, label, max length) — blank/None clears the value
    ("qualifications", "Qualifications", 255),
    ("about", "About", 1000),
)


def _optional_phone(value) -> str | None:
    """Doctor's WhatsApp number (password-reset codes). Blank/None = none."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return parse_phone(value)


def _optional_text(value, field: str, label: str, max_len: int) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return parse_str(value, field, label=label, max_len=max_len)


def _profile_fields(data: dict, *, partial: bool) -> dict:
    """designation / specialization from the catalog, plus optional qualifications / about.
    With partial=True absent keys are skipped."""
    out, errors = {}, {}
    for field, choices in (("designation", DESIGNATIONS), ("specialization", SPECIALIZATIONS)):
        if partial and field not in data:
            continue
        try:
            out[field] = parse_choice(data.get(field), field, choices, label=field)
        except ValidationError as err:
            errors.update(err.fields)
    for field, label, max_len in OPTIONAL_TEXT:
        if field not in data:
            continue
        try:
            out[field] = _optional_text(data[field], field, label, max_len)
        except ValidationError as err:
            errors.update(err.fields)
    if errors:
        raise ValidationError("Please fix the highlighted fields", errors)
    return out


class ManagerController:

    # ---------------- doctors ----------------
    @staticmethod
    def list_doctors(q: str | None, status: str | None):
        status = (status or "all").strip()
        if status not in ("all", "active", "inactive"):
            raise ValidationError("Invalid status", {"status": "Must be all, active or inactive"})
        active = None if status == "all" else status == "active"
        q = (q or "").strip()[:100] or None
        doctors = DoctorRepository.list_all(q=q, active=active)
        return {"data": [doctor_dict(d) for d in doctors]}, 200

    @staticmethod
    def get_doctor(doctor_id: int):
        doctor = DoctorRepository.get_by_id(doctor_id)
        if not doctor:
            return DOCTOR_NOT_FOUND
        return {"data": doctor_dict(doctor, _upcoming(doctor.id))}, 200

    @staticmethod
    def create_doctor(data: dict):
        """Creates the doctor's login (role 'doctor') and profile in one transaction."""
        errors, values = {}, {}
        try:
            values["name"], values["email"], values["password"] = validated_signup(
                data.get("name"), data.get("email"), data.get("password"))
        except ValidationError as err:
            errors.update(err.fields)
        try:
            values.update(_profile_fields(data, partial=False))
        except ValidationError as err:
            errors.update(err.fields)
        try:
            values["phone"] = _optional_phone(data.get("phone"))
        except ValidationError as err:
            errors.update(err.fields)
        if errors:
            raise ValidationError("Please fix the highlighted fields", errors)

        if UserRepository.email_exists(values["email"]):
            return EMAIL_TAKEN
        try:
            user = UserRepository.add(name=values["name"], email=values["email"],
                                      password_hash=hash_password(values["password"]), role="doctor",
                                      phone=values["phone"])
            doctor = DoctorRepository.add(user.id, values["designation"], values["specialization"])
            doctor.qualifications = values.get("qualifications")
            doctor.about = values.get("about")
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return EMAIL_TAKEN  # lost a race on users.email UNIQUE
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Creating doctor failed")
            return {"error": "Could not create the doctor, please try again"}, 500

        return {"message": "Doctor created", "data": doctor_dict(doctor, 0)}, 201

    @staticmethod
    def update_doctor(doctor_id: int, data: dict):
        """Partial update of name / email / password (reset) / designation / specialization."""
        doctor = DoctorRepository.get_by_id(doctor_id)
        if not doctor:
            return DOCTOR_NOT_FOUND

        errors, user_values = {}, {}
        parsers = {
            "name": lambda v: parse_str(v, "name", label="Name", min_len=3, max_len=100),
            "email": lambda v: parse_email(v),
            "password": lambda v: parse_str(v, "password", label="Password", min_len=6,
                                            max_len=MAX_PASSWORD_LEN, strip=False),
            "phone": _optional_phone,  # blank clears it
        }
        for field, parse in parsers.items():
            if field in data and not (field == "password" and data[field] in (None, "")):
                try:
                    user_values[field] = parse(data[field])
                except ValidationError as err:
                    errors.update(err.fields)
        try:
            profile_values = _profile_fields(data, partial=True)
        except ValidationError as err:
            errors.update(err.fields)
            profile_values = {}
        if errors:
            raise ValidationError("Please fix the highlighted fields", errors)

        if "email" in user_values and UserRepository.email_exists(user_values["email"],
                                                                  exclude_user_id=doctor.user_id):
            return EMAIL_TAKEN

        try:
            user = doctor.user
            if "name" in user_values:
                user.name = user_values["name"]
            if "email" in user_values:
                user.email = user_values["email"]
            if "password" in user_values:
                user.password_hash = hash_password(user_values["password"])
            if "phone" in user_values:
                user.phone = user_values["phone"]
            for field, value in profile_values.items():
                setattr(doctor, field, value)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return EMAIL_TAKEN
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Updating doctor %s failed", doctor_id)
            return {"error": "Could not update the doctor, please try again"}, 500

        return {"message": "Doctor updated", "data": doctor_dict(doctor)}, 200

    @staticmethod
    def set_doctor_active(doctor_id: int, data: dict):
        """Deactivate: hidden from patients and new bookings rejected at once (bookings take
        the doctor row FOR SHARE, so this waits for any booking in flight). Existing
        appointments are left alone — the response reports how many upcoming ones remain so
        the manager can cancel them. Fully reversible."""
        is_active = data.get("is_active")
        if not isinstance(is_active, bool):
            raise ValidationError("Invalid value", {"is_active": "Must be true or false"})
        try:
            doctor = DoctorRepository.get_by_id_for_update(doctor_id)
            if not doctor:
                return DOCTOR_NOT_FOUND
            DoctorRepository.set_active(doctor, is_active)
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Toggling doctor %s failed", doctor_id)
            return {"error": "Could not update the doctor, please try again"}, 500

        return {
            "message": "Doctor activated" if is_active else "Doctor deactivated",
            "data": doctor_dict(doctor, _upcoming(doctor.id)),
        }, 200

    # ---------------- patients (for booking on their behalf) ----------------
    @staticmethod
    def search_patients(q: str | None):
        q = (q or "").strip()[:100] or None
        patients = UserRepository.search_patients(q, limit=20)
        return {"data": [{"id": p.id, "name": p.name, "email": p.email, "phone": p.phone}
                         for p in patients]}, 200
