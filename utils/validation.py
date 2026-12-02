"""Request validation helpers.

Raise ValidationError from controllers/routes; the registered handler turns it into
400 {"error": "...", "fields": {field: message}}.
"""
import re
from datetime import date, datetime, time

from flask import jsonify, request


class ValidationError(Exception):
    def __init__(self, message: str = "Invalid request", fields: dict | None = None, status: int = 400):
        super().__init__(message)
        self.message = message
        self.fields = fields or {}
        self.status = status

    def to_response(self):
        body = {"error": self.message}
        if self.fields:
            body["fields"] = self.fields
        return jsonify(body), self.status


def register_validation_handler(app) -> None:
    @app.errorhandler(ValidationError)
    def _handle_validation_error(err: ValidationError):
        return err.to_response()


def get_json_body() -> dict:
    """Return the JSON object body, or raise if missing / not an object."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object")
    return data


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def require(data: dict, *fields: str) -> None:
    missing = {f: "This field is required" for f in fields if _is_blank(data.get(f))}
    if missing:
        raise ValidationError("Missing required fields", missing)


def parse_date(value, field: str = "date") -> date:
    """Strict YYYY-MM-DD."""
    if not isinstance(value, str):
        raise ValidationError("Invalid date", {field: "Use format YYYY-MM-DD"})
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError("Invalid date", {field: "Use format YYYY-MM-DD"})


def parse_time(value, field: str = "time") -> time:
    """Strict 24h HH:MM."""
    if not isinstance(value, str):
        raise ValidationError("Invalid time", {field: "Use 24h format HH:MM"})
    try:
        return datetime.strptime(value.strip(), "%H:%M").time()
    except ValueError:
        raise ValidationError("Invalid time", {field: "Use 24h format HH:MM"})


def parse_str(value, field: str, *, label: str, min_len: int = 1, max_len: int = 255,
              strip: bool = True) -> str:
    """Required string with length bounds. Messages match the frontend Zod schemas."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValidationError("Missing required fields", {field: f"{label} is required"})
    if not isinstance(value, str):
        raise ValidationError("Invalid value", {field: f"{label} must be text"})
    if strip:
        value = value.strip()
    if len(value) < min_len:
        raise ValidationError("Invalid value", {field: f"{label} must be at least {min_len} characters"})
    if len(value) > max_len:
        raise ValidationError("Invalid value", {field: f"{label} must be at most {max_len} characters"})
    return value


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def parse_email(value, field: str = "email") -> str:
    email = parse_str(value, field, label="Email", max_len=254)
    if not _EMAIL_RE.match(email):
        raise ValidationError("Invalid value", {field: "Please enter a valid email address"})
    return email


_PHONE_STRIP_RE = re.compile(r"[\s\-().]")
PHONE_ERROR = "Enter a valid mobile number, e.g. +91 98765 43210"


def parse_phone(value, field: str = "phone", *, default_country: str = "91") -> str:
    """Mobile number -> E.164 (+<country><number>). Mirrors frontend lib/phone.js.

    Accepts '+44 7700 900123', '0044…', and for the clinic's default country
    a bare 10-digit number ('98765 43210'), '0' + 10 digits, or '91' + 10 digits.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValidationError("Missing required fields", {field: "Mobile number is required"})
    if not isinstance(value, str):
        raise ValidationError("Invalid value", {field: PHONE_ERROR})
    raw = _PHONE_STRIP_RE.sub("", value.strip())
    if raw.startswith("00"):
        raw = "+" + raw[2:]

    if raw.startswith("+"):
        digits = raw[1:]
    elif len(raw) == 10:
        digits = default_country + raw
    elif len(raw) == 11 and raw.startswith("0"):
        digits = default_country + raw[1:]
    elif len(raw) == 12 and raw.startswith(default_country):
        digits = raw
    else:
        raise ValidationError("Invalid value", {field: PHONE_ERROR})

    # E.164: up to 15 digits, no leading 0. Indian mobiles start with 6-9.
    if not digits.isdigit() or not 8 <= len(digits) <= 15 or digits[0] == "0":
        raise ValidationError("Invalid value", {field: PHONE_ERROR})
    if digits.startswith("91") and (len(digits) != 12 or digits[2] not in "6789"):
        raise ValidationError("Invalid value", {field: PHONE_ERROR})
    return "+" + digits


def parse_choice(value, field: str, choices, *, label: str) -> str:
    """Required string that must be one of `choices` (exact match)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValidationError("Missing required fields", {field: f"Select your {label}"})
    if not isinstance(value, str) or value.strip() not in choices:
        raise ValidationError("Invalid value", {field: f"Select your {label}"})
    return value.strip()


def parse_int(value, field: str, min_value: int | None = None, max_value: int | None = None) -> int:
    """Accepts ints or digit strings; rejects bools/floats."""
    if isinstance(value, bool):
        raise ValidationError("Invalid number", {field: "Must be a whole number"})
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        value = int(value.strip())
    if not isinstance(value, int):
        raise ValidationError("Invalid number", {field: "Must be a whole number"})
    if min_value is not None and value < min_value:
        raise ValidationError("Invalid number", {field: f"Must be at least {min_value}"})
    if max_value is not None and value > max_value:
        raise ValidationError("Invalid number", {field: f"Must be at most {max_value}"})
    return value
