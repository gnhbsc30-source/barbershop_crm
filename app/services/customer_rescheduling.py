"""Move only the time of an owned appointment and record a single owner notice."""

from datetime import datetime, timedelta, timezone

from app.db import repositories
from app.db.database import ensure_customer_reschedules, read_snapshot, transaction
from app.services import customer_cancellation
from app.services.appointment_revision import appointment_etag, next_revision, parse_revision
from app.services.appointments import AppointmentBookingError
from app.services.availability import AvailabilityEngine
from app.services.available_slots import daily_slot_bounds, slots_for_booked_duration
from app.services.booking_confirmation import BookingConfigurationError


def _version(business_id, customer_id, row):
    return appointment_etag(business_id, row["updated_at"], [
        "customer-rescheduling", customer_id, row["appointment_id"], row["staff_id"],
        row["start_datetime"], row["end_datetime"], row["status"],
    ])


def rescheduling_preview(business_id, customer_id, row, policy, now, *, clock_ready):
    if row["status"] != "BOOKED":
        return {"state": "unavailable", "version": None}
    remaining = datetime.fromisoformat(row["start_datetime"]) - now
    if remaining <= timedelta(0):
        return {"state": "unavailable", "version": None}
    if not clock_ready or not policy.within_cutoff(remaining):
        return {"state": "contact", "version": None}
    return {"state": "available", "version": _version(business_id, customer_id, row)}


def validate_move(connection, business_id, customer_id, appointment_id, version, *, now):
    rows = repositories.get_customer_appointment_rows(
        connection, business_id, customer_id, appointment_id=appointment_id, include_revision=True)
    if not rows:
        raise AppointmentBookingError("APPOINTMENT_NOT_FOUND")
    row, = rows
    if _version(business_id, customer_id, row) != version:
        raise AppointmentBookingError("APPOINTMENT_VERSION_MISMATCH")
    if row["status"] != "BOOKED":
        raise AppointmentBookingError("APPOINTMENT_STATUS_FINAL")
    old_start = datetime.fromisoformat(row["start_datetime"])
    policy = customer_cancellation.cancellation_policy(connection, business_id)
    if not policy.within_cutoff(old_start - now()):
        raise AppointmentBookingError("CUSTOMER_RESCHEDULING_CLOSED")

    staff = repositories.get_staff(connection, business_id, row["staff_id"])
    if not staff or not staff["is_active"]:
        raise AppointmentBookingError("STAFF_NOT_FOUND")
    items = repositories.get_customer_appointment_items(connection, business_id, customer_id, [appointment_id])
    if not items or any(type(i["duration_minutes"]) is not int or i["duration_minutes"] <= 0 for i in items):
        raise BookingConfigurationError()
    duration = sum(item["duration_minutes"] for item in items)
    if old_start + timedelta(minutes=duration) != datetime.fromisoformat(row["end_datetime"]):
        raise BookingConfigurationError()
    service_ids = list(dict.fromkeys(item["service_id"] for item in items))
    if (len(repositories.get_services_by_ids(connection, business_id, service_ids)) != len(service_ids)
            or not AvailabilityEngine(connection).staff_supports_services(
                business_id=business_id, staff_id=row["staff_id"], service_ids=service_ids)):
        raise AppointmentBookingError("BOOKED_SERVICE_INACTIVE")
    return row, old_start, duration


def available_reschedule_slots(customer, appointment_id, expected_version, day):
    with read_snapshot(customer.connection):
        return slots_locked(customer.connection, customer.business_id, customer.principal.customer_id,
                            customer.appointments, appointment_id, expected_version, day,
                            now=customer_cancellation.cancellation_now)


def slots_locked(connection, business_id, customer_id, appointments, appointment_id, expected_version, day, *, now):
    row, old_start, duration = validate_move(connection, business_id, customer_id, appointment_id,
                                               expected_version, now=now)
    bounds = daily_slot_bounds(appointments, business_id, day)
    _, slots = slots_for_booked_duration(appointments, business_id, day,
        row["staff_id"], duration, bounds, exclude_id=appointment_id, exclude_start=old_start)
    return {"slots": slots}


def reschedule_customer_appointment(customer, appointment_id, expected_version, new_start):
    with transaction(customer.connection):
        move_locked(customer.connection, customer.business_id, customer.principal.customer_id, customer.appointments,
                    appointment_id, expected_version, new_start, now=customer_cancellation.cancellation_now)


def move_locked(connection, business_id, customer_id, appointments, appointment_id, expected_version, new_start, *, now, authorize_commit=None):
    """Shared move operation; authority established by caller inside the write transaction."""
    if not connection.in_transaction:
        raise RuntimeError("Rescheduling requires a write transaction")
    row, old_start, duration = validate_move(connection, business_id, customer_id, appointment_id,
                                               expected_version, now=now)
    if new_start == old_start:
        raise AppointmentBookingError("RESCHEDULE_UNCHANGED")
    appointments.validate_booking_policy(business_id=business_id, requested_start=new_start)
    new_end = new_start + timedelta(minutes=duration)
    if not AvailabilityEngine(connection).can_move_appointment(
        business_id=business_id, staff_id=row["staff_id"], start=new_start, end=new_end,
        appointment_id=appointment_id,
    ):
        raise AppointmentBookingError("APPOINTMENT_UNAVAILABLE")

    revision = next_revision(parse_revision(row["updated_at"]), datetime.now(timezone.utc).replace(tzinfo=None))
    ensure_customer_reschedules(connection)
    policy = customer_cancellation.cancellation_policy(connection, business_id)
    appointments.validate_booking_policy(business_id=business_id, requested_start=new_start)
    if authorize_commit is not None:
        authorize_commit()
    commit_now = now()
    if not policy.within_cutoff(old_start - commit_now):
        raise AppointmentBookingError("CUSTOMER_RESCHEDULING_CLOSED")
    if not repositories.move_customer_appointment(connection, business_id, customer_id, appointment_id,
                                                   start=new_start.isoformat(), end=new_end.isoformat(), revision=revision,
                                                   guest_now=commit_now):
        raise AppointmentBookingError("APPOINTMENT_VERSION_MISMATCH")
    repositories.record_customer_reschedule(
        connection, business_id, appointment_id, row["staff_id"],
        previous_start=row["start_datetime"], previous_end=row["end_datetime"],
        new_start=new_start.isoformat(), new_end=new_end.isoformat())
