"""Operator commands (run from backend/):

    flask --app app create-manager --name "Front Desk" --email desk@clinic.example --phone +919876543210
    flask --app app set-phone --email desk@clinic.example --phone +919876543210
    flask --app app whatsapp-test --phone +919876543210   # check the Twilio setup
    flask --app app complete-appointments        # cron, e.g. hourly

Managers can't self-register; this is the only way to create one.
"""
import click
from flask import Flask

from repositories.appointment_repository import AppointmentRepository
from repositories.user_repository import UserRepository
from route_handlers.auth_routehandler import validated_signup
from utils.security import hash_password
from utils.timeutils import clinic_now
from utils.validation import ValidationError, parse_phone


def _fail(err: ValidationError):
    raise click.ClickException("; ".join(f"{k}: {v}" for k, v in err.fields.items()))


@click.command("create-manager")
@click.option("--name", required=True, help="Manager's display name")
@click.option("--email", required=True, help="Login email")
@click.option("--phone", default=None, help="WhatsApp number, for password-reset codes")
@click.password_option(help="Prompted (hidden, with confirmation) when omitted")
def create_manager(name: str, email: str, phone: str | None, password: str) -> None:
    """Create a manager (clinic coordinator) account."""
    try:
        name, email, password = validated_signup(name, email, password)
        phone = parse_phone(phone) if phone else None
    except ValidationError as err:
        _fail(err)
    if UserRepository.email_exists(email):
        raise click.ClickException(f"A user with email {email} already exists")
    user = UserRepository.create(name=name, email=email, password_hash=hash_password(password),
                                 role="manager", phone=phone)
    click.echo(f"Manager #{user.id} created: {email}")


@click.command("set-phone")
@click.option("--email", required=True, help="The account's login email")
@click.option("--phone", required=True, help="WhatsApp number, e.g. +919876543210")
def set_phone(email: str, phone: str) -> None:
    """Set any account's WhatsApp number (used for password-reset codes)."""
    user = UserRepository.get_by_email(email.strip())
    if user is None:
        raise click.ClickException(f"No user with email {email}")
    try:
        phone = parse_phone(phone)
    except ValidationError as err:
        _fail(err)
    UserRepository.update_phone(user, phone)
    click.echo(f"{user.role.capitalize()} #{user.id} ({user.email}) phone set to {phone}")


@click.command("whatsapp-test")
@click.option("--phone", required=True, help="Number to message, e.g. +919876543210")
def whatsapp_test(phone: str) -> None:
    """Send one plain-text WhatsApp message to check the Twilio setup."""
    from flask import current_app
    from services.whatsapp_service import send_whatsapp

    try:
        phone = parse_phone(phone)
    except ValidationError as err:
        _fail(err)
    cfg = current_app.config
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM"):
        click.echo(f"{key}: {'set' if cfg.get(key) else 'MISSING'}")
    status, sid, error = send_whatsapp(
        phone, "Test message from DocAppointment. WhatsApp is working!",
        label="CLI test message", status_callback=False)
    click.echo(f"status={status} sid={sid} error_code={error}")
    hints = {
        "not_configured": "Add the TWILIO_* settings to backend/.env and run again.",
        "21211": "The 'To' number is invalid.",
        "63007": "TWILIO_WHATSAPP_FROM is not a WhatsApp sender on your account (sandbox: +14155238886).",
        "20003": "Wrong TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN.",
        "63015": "Sandbox: this number hasn't joined yet. Send 'join <your-code>' to the sandbox number first.",
        "63016": "Outside the 24h window: a template (Content SID) is required for this message.",
        "21654": ("No open WhatsApp session with this number. From THIS phone, send your sandbox "
                  "'join <code>' (or any message, if already joined) to +14155238886, then retry "
                  "within 24h."),
    }
    hint = hints.get(error or status)
    if hint:
        click.echo(f"Hint: {hint}")
    elif status in ("queued", "sent", "delivered", "read"):
        click.echo("Accepted by Twilio. Check the phone; if nothing arrives, see Twilio Console > Monitor > Logs.")


@click.command("complete-appointments")
def complete_appointments() -> None:
    """Mark scheduled appointments whose slot has ended (clinic time) as completed.
    The API already reports them as completed; this persists it."""
    now = clinic_now()
    count = AppointmentRepository.complete_ended(now.date(), now.time().replace(tzinfo=None))
    AppointmentRepository.commit()
    click.echo(f"Marked {count} appointment(s) completed")


def register_cli(app: Flask) -> None:
    app.cli.add_command(create_manager)
    app.cli.add_command(set_phone)
    app.cli.add_command(whatsapp_test)
    app.cli.add_command(complete_appointments)
