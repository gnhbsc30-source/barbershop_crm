"""Server-authoritative own-calendar moves with revocable standing permission."""

from datetime import datetime, timedelta, timezone

from app.db import repositories, staff_moves
from app.db.database import read_snapshot, transaction
from app.services.appointment_revision import appointment_etag, next_revision, parse_revision
from app.services.appointments import AppointmentBookingError, AppointmentService
from app.services.availability import AvailabilityEngine
from app.services.available_slots import daily_slot_bounds, slots_for_booked_duration
from app.services.booking_confirmation import BookingConfigurationError


class StaffMembershipRequired(PermissionError):
    pass


def resolve_staff(connection, business, user, expected):
    staff = repositories.get_active_staff_membership_id(connection, business_id=business, user_id=user)
    if staff is None or staff != expected:
        raise StaffMembershipRequired()
    return staff


def move_version(business, user, generation, row):
    return appointment_etag(business, row["updated_at"], [
        "staff-move", user, generation, row["appointment_id"], row["staff_id"],
        row["start_datetime"], row["end_datetime"], row["status"],
    ])


def _prepare(connection, principal, appointment_id, version):
    business, user = principal.business_id, principal.staff_user_id
    staff = resolve_staff(connection, business, user, principal.staff_id)
    generation = staff_moves.grant_generation(connection, business, staff, user)
    if generation is None:
        raise AppointmentBookingError("STAFF_MOVE_NOT_ALLOWED")
    rows = repositories.get_owner_appointment_rows(connection, business, staff_id=staff,
                                                    appointment_id=appointment_id, private_detail=False)
    if not rows:
        raise AppointmentBookingError("APPOINTMENT_NOT_FOUND")
    row, = rows
    if move_version(business, user, generation, row) != version:
        raise AppointmentBookingError("APPOINTMENT_VERSION_MISMATCH")
    old_start = datetime.fromisoformat(row["start_datetime"])
    if row["status"] != "BOOKED" or old_start <= datetime.now():
        raise AppointmentBookingError("APPOINTMENT_NOT_EDITABLE")
    items = repositories.get_owner_appointment_items(connection, business, [appointment_id])
    if not items or any(type(item["duration_minutes"]) is not int or item["duration_minutes"] <= 0 for item in items):
        raise BookingConfigurationError()
    duration = sum(item["duration_minutes"] for item in items)
    if old_start + timedelta(minutes=duration) != datetime.fromisoformat(row["end_datetime"]):
        raise BookingConfigurationError()
    services = list(dict.fromkeys(item["service_id"] for item in items))
    if (len(repositories.get_services_by_ids(connection, business, services)) != len(services)
            or not AvailabilityEngine(connection).staff_supports_services(
                business_id=business, staff_id=staff, service_ids=services)):
        raise AppointmentBookingError("BOOKED_SERVICE_INACTIVE")
    return row, old_start, duration


def read_move_slots(connection, principal, appointment_id, version, day):
    with read_snapshot(connection):
        row, old_start, duration = _prepare(connection, principal, appointment_id, version)
        service = AppointmentService(connection)
        business = principal.business_id
        bounds = daily_slot_bounds(service, business, day)
        _, slots = slots_for_booked_duration(service, business, day, row["staff_id"], duration, bounds,
                                             exclude_id=appointment_id, exclude_start=old_start)
        return {"slots": slots}


def move(connection, principal, appointment_id, version, start):
    business = principal.business_id
    with transaction(connection):
        row, old_start, duration = _prepare(connection, principal, appointment_id, version)
        if start == old_start:
            raise AppointmentBookingError("RESCHEDULE_UNCHANGED")
        AppointmentService(connection).validate_booking_policy(business_id=business, requested_start=start)
        end = start + timedelta(minutes=duration)
        if not AvailabilityEngine(connection).can_move_appointment(
            business_id=business, staff_id=row["staff_id"], start=start, end=end, appointment_id=appointment_id,
        ):
            raise AppointmentBookingError("APPOINTMENT_UNAVAILABLE")
        revision = next_revision(parse_revision(row["updated_at"]), datetime.now(timezone.utc).replace(tzinfo=None))
        # The tenant-scoped record, its ownership and permission were checked
        # under the same write lock. No other fields or booked snapshots change.
        repositories.update_owner_appointment_schedule(
            connection, business, appointment_id, staff_id=row["staff_id"], start=start.isoformat(),
            end=end.isoformat(), revision=revision, guest_now=datetime.now())
        staff_moves.record_move(connection, business, appointment_id, row["staff_id"], principal.staff_user_id,
                                row["staff_name"], row["start_datetime"], start.isoformat())
