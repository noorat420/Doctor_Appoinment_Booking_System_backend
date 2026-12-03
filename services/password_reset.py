"""Forgot password: a 6-digit code sent over WhatsApp, for every role.

Flow:
  1. POST /auth/password/forgot {email, portal}  -> request_reset()
     Always answers the same generic message, so it can't be used to find out which emails
     have accounts. A code is only sent when the account exists, belongs to `portal`, is
     active, and has a WhatsApp number on file.
  2. POST /auth/password/reset {email, portal, code, password} -> reset_password()

Safety:
  - Only an HMAC of the code is stored (keyed with SECRET_KEY, bound to the user id).
  - Codes expire after CODE_TTL; one active code per user; a new request replaces it.
  - MAX_ATTEMPTS wrong guesses burn the code. Requests within RESEND_COOLDOWN are ignored.
  - Both endpoints are also rate-limited per IP (RATELIMIT_PASSWORD_*).
  - The code is logged only when WhatsApp isn't configured AND the app runs in debug mode
    (local development).
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app

from extensions import db
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from services.whatsapp_service import send_whatsapp
from utils.security import hash_password
from utils.timeutils import utcnow

CODE_TTL = timedelta(minutes=10)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5

GENERIC_SENT = ("If an account with a WhatsApp number matches, we've sent it a 6-digit code. "
                "It expires in 10 minutes.")
INVALID_CODE = "That code is invalid or has expired"
TOO_MANY = "Too many wrong attempts. Please request a new code."


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite hands back naive datetimes; they're stored as UTC.
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _code_hash(user_id: int, code: str) -> str:
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _eligible(user, portal: str | None) -> bool:
    if user is None or (portal is not None and user.role != portal):
        return False
    if user.role == "doctor":
        doctor = DoctorRepository.get_by_user_id(user.id)
        if doctor is not None and not doctor.is_active:
            return False
    return True


def _clear(user) -> None:
    user.reset_code_hash = None
    user.reset_expires_at = None
    user.reset_attempts = 0


def message_body(code: str) -> str:
    return (f"Your DocAppointment password reset code is {code}. It expires in "
            f"{int(CODE_TTL.total_seconds() // 60)} minutes.\n\n"
            "If you didn't ask to reset your password, you can ignore this message.")


def request_reset(email: str, portal: str | None) -> None:
    """Issue and send a code if the account qualifies. Never reveals whether it did."""
    user = UserRepository.get_by_email(email)
    if not _eligible(user, portal):
        return
    if not user.phone:
        current_app.logger.info("Password reset for user %s skipped: no WhatsApp number", user.id)
        return

    now = utcnow()
    sent_at = _aware(user.reset_sent_at)
    if sent_at is not None and now - sent_at < RESEND_COOLDOWN:
        return  # the previous code is still on its way

    code = f"{secrets.randbelow(1_000_000):06d}"
    user.reset_code_hash = _code_hash(user.id, code)
    user.reset_expires_at = now + CODE_TTL
    user.reset_sent_at = now
    user.reset_attempts = 0
    db.session.commit()

    try:
        status, _, _ = send_whatsapp(
            user.phone,
            message_body(code),
            label=f"password reset code for user {user.id}",
            content_sid=current_app.config.get("TWILIO_PASSWORD_RESET_CONTENT_SID"),
            variables={"1": code},
            status_callback=False,  # the status webhook only tracks appointment messages
            log_body=current_app.debug,
        )
    except Exception:
        current_app.logger.exception("Sending password reset code to user %s failed", user.id)
        return
    if status not in ("queued", "sent", "delivered", "read", "not_configured"):
        current_app.logger.warning("Password reset code for user %s not sent: %s", user.id, status)


def reset_password(email: str, portal: str | None, code: str, new_password: str):
    """Check the code and set the new password. Returns a (body, status) response."""
    user = UserRepository.get_by_email(email)
    if not _eligible(user, portal) or not user.reset_code_hash:
        return {"error": INVALID_CODE, "fields": {"code": INVALID_CODE}}, 400

    expires = _aware(user.reset_expires_at)
    if expires is None or utcnow() >= expires:
        _clear(user)
        db.session.commit()
        return {"error": INVALID_CODE, "fields": {"code": INVALID_CODE}}, 400

    if user.reset_attempts >= MAX_ATTEMPTS:
        return {"error": TOO_MANY, "fields": {"code": TOO_MANY}}, 400

    if not hmac.compare_digest(user.reset_code_hash, _code_hash(user.id, code)):
        user.reset_attempts += 1
        if user.reset_attempts >= MAX_ATTEMPTS:
            _clear(user)
            db.session.commit()
            return {"error": TOO_MANY, "fields": {"code": TOO_MANY}}, 400
        db.session.commit()
        return {"error": INVALID_CODE, "fields": {"code": INVALID_CODE}}, 400

    user.password_hash = hash_password(new_password)
    _clear(user)
    db.session.commit()
    return {"message": "Password updated. You can now sign in with your new password."}, 200
