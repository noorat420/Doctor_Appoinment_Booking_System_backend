"""Operator commands (run from backend/):

    flask --app app create-manager --name "Front Desk" --email desk@clinic.example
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
from utils.validation import ValidationError


@click.command("create-manager")
@click.option("--name", required=True, help="Manager's display name")
@click.option("--email", required=True, help="Login email")
@click.password_option(help="Prompted (hidden, with confirmation) when omitted")
def create_manager(name: str, email: str, password: str) -> None:
    """Create a manager (clinic coordinator) account."""
    try:
        name, email, password = validated_signup(name, email, password)
    except ValidationError as err:
        raise click.ClickException("; ".join(f"{k}: {v}" for k, v in err.fields.items()))
    if UserRepository.email_exists(email):
        raise click.ClickException(f"A user with email {email} already exists")
    user = UserRepository.create(name=name, email=email, password_hash=hash_password(password),
                                 role="manager")
    click.echo(f"Manager #{user.id} created: {email}")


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
    app.cli.add_command(complete_appointments)
