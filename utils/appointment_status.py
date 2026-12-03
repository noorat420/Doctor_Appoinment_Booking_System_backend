"""Appointment status as reported by the API.

A 'scheduled' appointment whose slot has *ended* (clinic time) is reported as 'completed',
whether or not `flask complete-appointments` has persisted that yet.
"""
from datetime import datetime

from models.appointment import CANCELLED, COMPLETED, SCHEDULED
from utils.timeutils import clinic_datetime, clinic_now


def slot_has_ended(slot, now: datetime | None = None) -> bool:
    return clinic_datetime(slot.date, slot.end_time) <= clinic_now(now)


def slot_has_started(slot, now: datetime | None = None) -> bool:
    return clinic_datetime(slot.date, slot.start_time) <= clinic_now(now)


def effective_status(appt, now: datetime | None = None) -> str:
    if appt.status == SCHEDULED and slot_has_ended(appt.slot, now):
        return COMPLETED
    return appt.status


__all__ = ["effective_status", "slot_has_ended", "slot_has_started", "SCHEDULED", "CANCELLED", "COMPLETED"]
