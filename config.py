import os
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Dev-only fallbacks. In production these must be overridden by real env vars.
DEV_SECRET_KEY = "dev-secret"
DEV_JWT_SECRET_KEY = "jwt-dev-secret"

REQUIRED_IN_PRODUCTION = {
    "SECRET_KEY": DEV_SECRET_KEY,
    "JWT_SECRET_KEY": DEV_JWT_SECRET_KEY,
    "DATABASE_URL": None,
}


def database_url() -> str:
    """DATABASE_URL (e.g. Neon's postgresql://…?sslmode=require), else local SQLite.
    Accepts the legacy postgres:// scheme, which SQLAlchemy 2 rejects."""
    url = (os.getenv("DATABASE_URL") or "").strip() or "sqlite:///local.db"
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def is_production() -> bool:
    """Render sets RENDER=true automatically; FLASK_ENV/APP_ENV allow explicit opt-in."""
    return (
        os.getenv("RENDER", "").lower() == "true"
        or os.getenv("FLASK_ENV", "").lower() == "production"
        or os.getenv("APP_ENV", "").lower() == "production"
    )


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", DEV_SECRET_KEY)
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", DEV_JWT_SECRET_KEY)
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=int(os.getenv("JWT_ACCESS_TOKEN_HOURS", "8")))

    SQLALCHEMY_DATABASE_URI = database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Neon closes idle connections; check before use and recycle periodically.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 300}

    # WhatsApp patient notifications via Twilio (services/whatsapp_service.py).
    # Unset ACCOUNT_SID/AUTH_TOKEN/WHATSAPP_FROM = disabled: messages are only logged and
    # appointments are marked 'not_configured' (shown as "call patient" to the doctor).
    TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
    TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
    TWILIO_WHATSAPP_FROM = os.getenv("TWILIO_WHATSAPP_FROM")  # e.g. +14155238886 (sandbox)
    # Approved WhatsApp templates (Twilio Content SIDs, HX…). Required outside the sandbox:
    # WhatsApp only allows business-initiated messages that use an approved template.
    # Unset = send a plain-text body (works in the Twilio sandbox).
    TWILIO_CONFIRMATION_CONTENT_SID = os.getenv("TWILIO_CONFIRMATION_CONTENT_SID")
    TWILIO_CANCELLATION_CONTENT_SID = os.getenv("TWILIO_CANCELLATION_CONTENT_SID")
    # Password-reset code template ({{1}} = 6-digit code), e.g. an "Authentication" template.
    TWILIO_PASSWORD_RESET_CONTENT_SID = os.getenv("TWILIO_PASSWORD_RESET_CONTENT_SID")
    # Public URL of POST /webhooks/twilio/status, e.g. https://api.example.com/webhooks/twilio/status.
    # Twilio reports delivery results (incl. "not a WhatsApp user") here. Unset = no delivery
    # tracking: status stays 'queued' after Twilio accepts the message.
    TWILIO_STATUS_CALLBACK_URL = os.getenv("TWILIO_STATUS_CALLBACK_URL")

    # Slot dates/times are clinic-local wall time in this zone.
    CLINIC_TIMEZONE = os.getenv("CLINIC_TIMEZONE", "Asia/Kolkata")

    # Rate limiting (Flask-Limiter). Memory storage is per process — fine for a single
    # Render instance; use e.g. redis://… here if the API is ever scaled out.
    RATELIMIT_ENABLED = os.getenv("RATELIMIT_ENABLED", "true").lower() != "false"
    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True  # X-RateLimit-* and Retry-After
    RATELIMIT_LOGIN = os.getenv("RATELIMIT_LOGIN", "10 per minute;30 per hour")  # failed attempts only
    RATELIMIT_REGISTER = os.getenv("RATELIMIT_REGISTER", "10 per hour")
    RATELIMIT_BOOKING = os.getenv("RATELIMIT_BOOKING", "20 per minute")
    # Forgot-password: code requests and code checks, per client IP.
    RATELIMIT_PASSWORD_FORGOT = os.getenv("RATELIMIT_PASSWORD_FORGOT", "5 per 15 minutes;20 per day")
    RATELIMIT_PASSWORD_RESET = os.getenv("RATELIMIT_PASSWORD_RESET", "10 per 15 minutes")

    # Reverse proxies in front of the app (Render's load balancer = 1). Needed so rate
    # limits see the real client IP from X-Forwarded-For instead of the proxy's.
    TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "1" if is_production() else "0"))


def validate_config(app) -> None:
    """Fail fast on startup instead of running with unsafe or broken settings."""
    tz_name = app.config.get("CLINIC_TIMEZONE")
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise RuntimeError(f"CLINIC_TIMEZONE '{tz_name}' is not a valid IANA timezone")

    if app.config.get("TESTING") or not is_production():
        return

    problems = []
    for key, dev_default in REQUIRED_IN_PRODUCTION.items():
        if not os.getenv(key):
            problems.append(f"{key} is not set")
        elif dev_default is not None and os.getenv(key) == dev_default:
            problems.append(f"{key} is still the dev default")
    if problems:
        raise RuntimeError("Unsafe production config: " + "; ".join(problems))
