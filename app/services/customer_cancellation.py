"""Cancellation policy, owned appointment mutation, and its durable owner notice."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

from app.db import repositories
from app.db.database import ensure_customer_cancellations, transaction
from app.services.appointment_revision import appointment_etag, next_revision, parse_revision
from app.services.appointments import AppointmentBookingError
from app.services.booking_confirmation import BookingConfigurationError

DEFAULT_CUTOFF_HOURS = 4
MAX_CUTOFF_HOURS = 2160


@dataclass(frozen=True)
class CancellationPolicy:
    hours: int
    enabled: bool

    def allows(self, remaining: timedelta) -> bool:
        return self.enabled and self.within_cutoff(remaining)

    def within_cutoff(self, remaining: timedelta) -> bool:
        return remaining > timedelta(0) and remaining // timedelta(hours=1) >= self.hours


def cancellation_policy(connection, business_id):
    settings = repositories.get_business_settings(connection, business_id)
    if settings is None:
        return CancellationPolicy(DEFAULT_CUTOFF_HOURS, True)
    hours = settings["cancellation_cutoff_hours"]
    enabled = settings["allow_customer_cancel"]
    if type(hours) is not int or hours < 0 or type(enabled) is not int or enabled not in (0, 1):
        raise BookingConfigurationError()
    return CancellationPolicy(hours, bool(enabled))


def business_contact_phone(connection, business_id):
    phone = repositories.get_business_contact_phone(connection, business_id)
    if not isinstance(phone, str) or len(phone) > 40:
        return None
    value = re.sub(r"[ ()-]", "", phone.strip())
    return value if re.fullmatch(r"\+?[0-9]{7,15}", value) else None


def cancellation_version(business_id, customer_id, row):
    return appointment_etag(business_id, row["updated_at"], [
        "customer-cancellation", customer_id, row["appointment_id"], row["staff_id"],
        row["start_datetime"], row["end_datetime"], row["status"],
    ])


def cancellation_now():
    return datetime.now()


def cancellation_preview(business_id, customer_id, row, policy, now, *, clock_ready):
    if row["status"] != "BOOKED":
        return {"state": "unavailable", "version": None}
    remaining = datetime.fromisoformat(row["start_datetime"]) - now
    if remaining <= timedelta(0):
        return {"state": "unavailable", "version": None}
    if not clock_ready or not policy.allows(remaining):
        return {"state": "contact", "version": None}
    return {"state": "available", "version": cancellation_version(business_id, customer_id, row)}


def cancel_customer_appointment(connection, business_id, customer_id, appointment_id, expected_version):
    with transaction(connection):
        cancel_locked(connection, business_id, customer_id, appointment_id, expected_version, now=cancellation_now)


def cancel_locked(connection, business_id, customer_id, appointment_id, expected_version, *, now, authorize_commit=None):
    """Shared cancellation domain operation; caller owns authorized write transaction."""
    if not connection.in_transaction:
        raise RuntimeError("Cancellation requires a write transaction")
    rows = repositories.get_customer_appointment_rows(
        connection, business_id, customer_id, appointment_id=appointment_id, include_revision=True)
    if not rows:
        raise AppointmentBookingError("APPOINTMENT_NOT_FOUND")
    row, = rows
    if cancellation_version(business_id, customer_id, row) != expected_version:
        raise AppointmentBookingError("APPOINTMENT_VERSION_MISMATCH")
    if row["status"] != "BOOKED":
        raise AppointmentBookingError("APPOINTMENT_STATUS_FINAL")
    remaining = datetime.fromisoformat(row["start_datetime"]) - now()
    if not cancellation_policy(connection, business_id).allows(remaining):
        raise AppointmentBookingError("CUSTOMER_CANCELLATION_CLOSED")

    utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
    cancelled_at = utc_now.isoformat(sep=" ", timespec="microseconds")
    revision = next_revision(parse_revision(row["updated_at"]), utc_now)
    ensure_customer_cancellations(connection)
    policy = cancellation_policy(connection, business_id)
    if authorize_commit is not None:
        authorize_commit()
    commit_now = now()
    if not policy.allows(datetime.fromisoformat(row["start_datetime"]) - commit_now):
        raise AppointmentBookingError("CUSTOMER_CANCELLATION_CLOSED")
    if not repositories.cancel_customer_appointment(
        connection, business_id, customer_id, appointment_id, cancelled_at=cancelled_at, revision=revision,
        guest_now=commit_now
    ):
        raise AppointmentBookingError("APPOINTMENT_VERSION_MISMATCH")
    repositories.record_customer_cancellation(connection, business_id, appointment_id, cancelled_at)
