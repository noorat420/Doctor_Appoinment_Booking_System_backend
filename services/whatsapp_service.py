"""Patient WhatsApp notifications via Twilio (REST API over `requests`; no SDK).

Rules:
  - Appointment messages go to the PATIENT only (booking confirmation + cancellation).
    Doctors see their schedule in the doctor portal. The one message any role can get is a
    password-reset code (services/password_reset.py, via send_whatsapp).
  - WhatsApp only, no SMS fallback. If the patient can't be reached (no number, not on
    WhatsApp, Twilio error, not configured) the appointment's `whatsapp_status` says so and
    the manager portal flags it so clinic staff can phone the patient.
  - Never raises: a notification problem must not break a booking or cancellation.

Delivery results arrive later on POST /webhooks/twilio/status (see apply_status_callback).
"""
import base64
import hashlib
import hmac
import json
import re
from datetime import datetime

import requests
from flask import current_app

from extensions import db
from models.appointment import Appointment

TWILIO_MESSAGES_URL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
TIMEOUT_SECONDS = 10

OK_STATUSES = ("queued", "sent", "delivered", "read")
PROBLEM_STATUSES = ("failed", "no_number", "error", "not_configured")

# Twilio message status -> ours, plus a rank so late/out-of-order callbacks never move
# an appointment backwards (e.g. 'sent' arriving after 'delivered').
_TWILIO_STATUS = {
    "accepted": "queued", "scheduled": "queued", "queued": "queued", "sending": "queued",
    "sent": "sent", "delivered": "delivered", "read": "read",
    "failed": "failed", "undelivered": "failed", "canceled": "failed",
}
_RANK = {"queued": 0, "sent": 1, "delivered": 2, "read": 3}


def _post(url: str, data: dict, auth: tuple[str, str]):
    """HTTP seam (tests replace this)."""
    return requests.post(url, data=data, auth=auth, timeout=TIMEOUT_SECONDS)


# ---------------------------------------------------------------- message content

def _clean(value) -> str:
    """User-entered text -> one line. WhatsApp template variables reject newlines/tabs
    and runs of spaces, and a name shouldn't be able to inject extra lines anyway."""
    return re.sub(r"\s+", " ", str(value or "")).strip()[:100]


def _pretty_date(iso: str) -> str:
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%a, %d %b %Y")


def _pretty_time(hhmm: str) -> str:
    return datetime.strptime(hhmm, "%H:%M").strftime("%I:%M %p").lstrip("0")


def _details(appt: Appointment) -> dict:
    slot, doctor = appt.slot, appt.doctor
    return {
        "patient": _clean(appt.patient.name),
        "doctor": _clean(doctor.user.name),
        "specialization": _clean(doctor.specialization),
        "date": _pretty_date(slot.date.isoformat()),
        "start": _pretty_time(slot.start_time.strftime("%H:%M")),
        "end": _pretty_time(slot.end_time.strftime("%H:%M")),
    }


def build_body(kind: str, appt: Appointment) -> str:
    """Plain-text message (Twilio sandbox / inside the 24h session window).
    Keep it in sync with the approved templates' wording."""
    d = _details(appt)
    if kind == "confirmation":
        return (
            f"Hi {d['patient']}, your appointment is confirmed.\n\n"
            f"Doctor: Dr. {d['doctor']} ({d['specialization']})\n"
            f"Date: {d['date']}\n"
            f"Time: {d['start']} - {d['end']}\n\n"
            "Please arrive 10 minutes early. - DocAppointment"
        )
    by_clinic = appt.cancelled_by in ("manager", "doctor")  # 'doctor' = legacy rows
    return (
        f"Hi {d['patient']}, your appointment with Dr. {d['doctor']} on {d['date']} "
        f"at {d['start']} has been cancelled{' by the clinic' if by_clinic else ''}.\n\n"
        "You can book a new time in the DocAppointment app."
    )


def template_variables(appt: Appointment) -> dict:
    """Variables for the approved templates: {{1}} patient, {{2}} doctor, {{3}} date,
    {{4}} start-end time. Same order for both templates."""
    d = _details(appt)
    return {"1": d["patient"], "2": f"Dr. {d['doctor']}", "3": d["date"], "4": f"{d['start']} - {d['end']}"}


# ---------------------------------------------------------------- sending

def _configured(cfg) -> bool:
    return bool(cfg.get("TWILIO_ACCOUNT_SID") and cfg.get("TWILIO_AUTH_TOKEN") and cfg.get("TWILIO_WHATSAPP_FROM"))


def _wa(number: str) -> str:
    return number if number.startswith("whatsapp:") else f"whatsapp:{number}"


def send_whatsapp(phone: str | None, body: str, *, label: str,
                  content_sid: str | None = None, variables: dict | None = None,
                  status_callback: bool = True, log_body: bool = True) -> tuple[str, str | None, str | None]:
    """Send one WhatsApp message. Returns (status, message_sid, error_code).
    `content_sid` + `variables` = approved template (needed outside the 24h session window);
    otherwise `body` is sent as plain text. `label` is for logs only. May raise on network
    errors; callers decide how to handle that."""
    cfg = current_app.config
    if not phone:
        return "no_number", None, None
    if not _configured(cfg):
        if log_body:
            current_app.logger.info("WhatsApp disabled; would send %s to %s:\n%s", label, phone, body)
        else:
            current_app.logger.info("WhatsApp disabled; not sending %s to %s", label, phone)
        return "not_configured", None, None

    data = {"To": _wa(phone), "From": _wa(cfg["TWILIO_WHATSAPP_FROM"])}
    if content_sid:
        data["ContentSid"] = content_sid
        data["ContentVariables"] = json.dumps(variables or {})
    else:
        data["Body"] = body
    if status_callback and cfg.get("TWILIO_STATUS_CALLBACK_URL"):
        data["StatusCallback"] = cfg["TWILIO_STATUS_CALLBACK_URL"]

    res = _post(TWILIO_MESSAGES_URL.format(sid=cfg["TWILIO_ACCOUNT_SID"]), data,
                (cfg["TWILIO_ACCOUNT_SID"], cfg["TWILIO_AUTH_TOKEN"]))
    try:
        reply = res.json()
    except ValueError:
        reply = {}
    if res.status_code in (200, 201):
        status = _TWILIO_STATUS.get(reply.get("status"), "queued")
        return status, reply.get("sid"), None
    # e.g. 21211 invalid 'To', 63007 bad 'From', 20003 bad credentials
    code = str(reply.get("code") or res.status_code)
    current_app.logger.warning("Twilio rejected %s: %s %s", label, code, reply.get("message"))
    return "failed", None, code


def _deliver(kind: str, appt: Appointment) -> tuple[str, str | None, str | None]:
    """Returns (status, message_sid, error_code)."""
    return send_whatsapp(
        appt.patient.phone,
        build_body(kind, appt),
        label=f"{kind} for appointment {appt.id}",
        content_sid=current_app.config.get(f"TWILIO_{kind.upper()}_CONTENT_SID"),
        variables=template_variables(appt),
    )


def notify_patient(appointment_id: int, kind: str) -> str | None:
    """Send `kind` ('confirmation' | 'cancellation') to the appointment's patient and record
    the outcome on the appointment. Call AFTER the booking/cancel transaction committed.
    Returns the recorded status (None if even recording failed)."""
    try:
        appt = db.session.get(Appointment, appointment_id)
        if appt is None:
            return None
        try:
            status, sid, error = _deliver(kind, appt)
        except Exception:
            current_app.logger.exception("WhatsApp %s failed for appointment %s", kind, appointment_id)
            status, sid, error = "error", None, None
        appt.whatsapp_kind, appt.whatsapp_status = kind, status
        appt.whatsapp_sid, appt.whatsapp_error = sid, error
        db.session.commit()
        return status
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Recording WhatsApp %s failed for appointment %s", kind, appointment_id)
        return None


# ---------------------------------------------------------------- status webhook

def valid_twilio_signature(url: str, params, signature: str | None) -> bool:
    """Twilio request signing: base64(HMAC-SHA1(auth_token, url + sorted key/value pairs)).
    `params` = iterable of (key, value) form pairs (repeat keys allowed)."""
    token = current_app.config.get("TWILIO_AUTH_TOKEN")
    if not token or not signature:
        return False
    payload = url + "".join(k + v for k, v in sorted(params))
    expected = base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(expected, signature)


def apply_status_callback(message_sid: str | None, twilio_status: str | None, error_code: str | None) -> bool:
    """Update the appointment that owns `message_sid`. Returns False if unknown."""
    if not message_sid:
        return False
    appt = Appointment.query.filter_by(whatsapp_sid=message_sid).first()
    if appt is None:
        return False
    new = _TWILIO_STATUS.get((twilio_status or "").lower())
    if new is None:
        return True  # status we don't track; acknowledge
    if new == "failed":
        # 63003 = recipient is not a WhatsApp user
        appt.whatsapp_status, appt.whatsapp_error = "failed", (error_code or None)
    elif appt.whatsapp_status in _RANK and _RANK[new] > _RANK[appt.whatsapp_status]:
        appt.whatsapp_status = new
    db.session.commit()
    return True
