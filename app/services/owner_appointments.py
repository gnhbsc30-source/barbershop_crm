"""Tenant-scoped owner appointment reads and commands."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from secrets import compare_digest
import hashlib
import json

from app.core import booking_clock
from app.db import repositories, staff_moves
from app.db.database import ensure_owner_booking_attempts, read_snapshot, transaction
from app.exceptions.customer import CustomerAlreadyExistsError
from app.services.appointment_revision import appointment_etag, next_revision, parse_revision
from app.services.appointments import AppointmentBookingError, AppointmentService, ResolvedAppointmentItem
from app.services.availability import AvailabilityEngine
from app.services.booking_confirmation import BookingConfigurationError
from app.services.customer_booking import item_summary
from app.services.customer_cancellation import cancellation_policy
from app.services.customers import create_customer


class OwnerAppointmentError(AppointmentBookingError):
    """Owner-specific domain rejection."""


NO_SHOW_GRACE = timedelta(minutes=5)


class OwnerAppointments:
    def __init__(self, connection, principal):
        self.connection = connection
        self.business_id = principal.business_id
        self.owner_user_id = principal.owner_user_id

    def calendar(self, *, start, end, staff_id, limit, after):
        with read_snapshot(self.connection):
            business = repositories.get_booking_business(self.connection, self.business_id)
            if business is None:
                raise OwnerAppointmentError("UNAUTHENTICATED")
            if staff_id is not None and repositories.get_staff(self.connection, self.business_id, staff_id) is None:
                raise OwnerAppointmentError("STAFF_NOT_FOUND")
            rows = repositories.get_owner_appointment_rows(
                self.connection, self.business_id, start=start, end=end, staff_id=staff_id,
                limit=limit + 1, after=after)
            appointments = self._with_items(rows[:limit])
            next_key = (appointments[-1]["start_datetime"], appointments[-1]["appointment_id"]) if len(rows) > limit else None
            # Calendar reads remain available if scheduling clock validation
            # fails. Time-relative dashboard hints use this same scoped read,
            # not an assumed browser clock or a separate mutation policy.
            ready = booking_clock.scheduling_clock_ready(business["timezone"])
            as_of = None
            if ready:
                try:
                    observed = datetime.now(ZoneInfo(business["timezone"]))
                    if observed.utcoffset() is None:
                        ready = False
                    else:
                        as_of = observed.isoformat(timespec="microseconds")
                except (ValueError, OSError, KeyError, OverflowError):
                    ready = False
            return business["timezone"], appointments, next_key, ready, as_of

    def detail(self, appointment_id):
        with read_snapshot(self.connection):
            return self._detail(appointment_id)

    def _detail(self, appointment_id, *, include_revision=False):
        rows = repositories.get_owner_appointment_rows(
            self.connection, self.business_id, appointment_id=appointment_id)
        if not rows:
            raise OwnerAppointmentError("APPOINTMENT_NOT_FOUND")
        detail, = self._with_items(rows)
        revision = detail.pop("updated_at")
        parsed = parse_revision(revision)
        etag = appointment_etag(self.business_id, revision, detail)
        return (detail, etag, parsed) if include_revision else (detail, etag)

    def customers(self, *, limit, after_id, name_prefix, phone):
        rows = repositories.list_owner_customers(
            self.connection, self.business_id, limit=limit + 1, after_id=after_id,
            name_prefix=name_prefix, phone=phone)
        return {"customers": rows[:limit],
                "next_after_id": rows[limit - 1]["customer_id"] if len(rows) > limit else None}

    def personal_booking_links(self):
        rows = repositories.list_bookable_staff_identities(self.connection, self.business_id, limit=201)
        if len(rows) > 200:
            raise OwnerAppointmentError("BOOKING_OPTIONS_LIMIT_EXCEEDED")
        return {"staff": [{"staff_id": row["id"], "staff_name": row["name"]} for row in rows]}

    def _staff_permission_version(self, row):
        return appointment_etag(self.business_id, str(row["generation"]),
                                ["staff-move-grant", row["staff_id"], row["user_id"], row["enabled"]])

    def staff_permissions(self, *, after, limit):
        with read_snapshot(self.connection):
            rows = staff_moves.list_members(self.connection, self.business_id, after=after, limit=limit + 1)
            return {"staff": [{"staff_id": row["staff_id"], "staff_name": row["staff_name"],
                               "enabled": bool(row["enabled"]), "version": self._staff_permission_version(row)}
                              for row in rows[:limit]],
                    "next_after_id": rows[limit - 1]["staff_id"] if len(rows) > limit else None,
                    "moves": staff_moves.recent_moves(self.connection, self.business_id)}

    def set_staff_move_permission(self, staff_id, version, enabled):
        with transaction(self.connection):
            owner = repositories.get_user_account_identity(self.connection, self.business_id, self.owner_user_id)
            if (owner is None or owner["role"] != "OWNER" or not owner["is_active"]
                    or not owner["business_is_active"]):
                raise OwnerAppointmentError("UNAUTHENTICATED")
            row = staff_moves.find_member(self.connection, self.business_id, staff_id)
            if row is None:
                raise OwnerAppointmentError("STAFF_NOT_FOUND")
            if not compare_digest(self._staff_permission_version(row), version):
                raise OwnerAppointmentError("APPOINTMENT_VERSION_MISMATCH")
            staff_moves.ensure_tables(self.connection)
            staff_moves.set_grant(self.connection, self.business_id, staff_id, row["user_id"], enabled)

    def booking_options(self, service_ids):
        with read_snapshot(self.connection):
            services, staff = repositories.list_owner_booking_catalog(self.connection, self.business_id, 201)
            if len(services) > 200 or len(staff) > 200:
                raise OwnerAppointmentError("BOOKING_OPTIONS_LIMIT_EXCEEDED")
            if service_ids:
                if not set(service_ids).issubset(row["service_id"] for row in services):
                    raise OwnerAppointmentError("SERVICE_NOT_FOUND")
                eligible = AvailabilityEngine(self.connection).get_eligible_staff(self.business_id, service_ids)
                resolver = AppointmentService(self.connection)
                staff = [
                    {"staff_id": row["id"], "staff_name": row["name"], "quote": item_summary(
                        resolver.resolve_staff_services(business_id=self.business_id,
                                                        staff_id=row["id"], service_ids=service_ids))}
                    for row in sorted(eligible, key=lambda row: row["id"])
                ]
            return {"services": services, "staff": staff}

    def quote(self, data):
        with read_snapshot(self.connection):
            service = AppointmentService(self.connection)
            items = service.resolve_staff_services(
                business_id=self.business_id, staff_id=data.staff_id, service_ids=data.service_ids)
            service.validate_booking_policy(business_id=self.business_id,
                                             requested_start=datetime.fromisoformat(data.start_datetime))
            availability = AvailabilityEngine(self.connection).check(
                self.business_id, data.service_ids, data.start_datetime,
                {"type": "SPECIFIC", "staff_id": data.staff_id})
            if not availability.available:
                return {"available": False, "reason": availability.reason, "quote": None}
            terms = item_summary(items)
            for item in terms["items"]:
                del item["service_name"]
            return {"available": True, "reason": None, "quote": {
                "staff_id": data.staff_id, "start_datetime": availability.start_datetime,
                "end_datetime": availability.end_datetime, "confirmation": terms}}

    def book(self, data, prepare_response, *, attempt_key=None):
        response = None

        def before_commit(result):
            nonlocal response
            response = prepare_response(*self._detail(result.appointment_id))

        service = AppointmentService(self.connection)
        arguments = {
            "business_id": self.business_id, "start_datetime": data.start_datetime,
            "service_ids": data.service_ids, "confirmation": data.confirmation.domain(),
            "notes": data.notes, "before_commit": before_commit, "require_active_customer": True,
        }
        # Preserve the preexisting unkeyed API path for existing consumers.
        if attempt_key is None and data.customer.type == "EXISTING":
            service.book(customer_id=data.customer.customer_id,
                         staff_selection={"type": "SPECIFIC", "staff_id": data.staff_id}, **arguments)
            return response

        with transaction(self.connection):
            if attempt_key is not None:
                ensure_owner_booking_attempts(self.connection)
                payload = data.model_dump(mode="json")
                # Compare the validated business-local time without losing microseconds.
                # ISO serialization removes representational differences, not precision.
                payload["start_datetime"] = datetime.fromisoformat(data.start_datetime).isoformat()
                encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
                digest = hashlib.sha256(encoded.encode()).hexdigest()
                previous = self._booking_attempt(attempt_key)
                if previous is not None:
                    if previous["appointment_id"] is None:
                        raise OwnerAppointmentError("BOOKING_ATTEMPT_CLOSED")
                    if previous["request_digest"] != digest:
                        raise OwnerAppointmentError("BOOKING_ATTEMPT_MISMATCH")
                    return prepare_response(*self._detail(previous["appointment_id"]))

            customer_id = self._booking_customer(data.customer)
            result = service._book_in_transaction(customer_id=customer_id, staff_id=data.staff_id, **arguments)
            if attempt_key is not None:
                repositories.create_owner_booking_attempt(
                    self.connection, self.business_id, self.owner_user_id, attempt_key, digest, result.appointment_id)
        return response

    def _booking_customer(self, customer):
        if customer.type == "EXISTING":
            return customer.customer_id
        try:
            return create_customer(self.connection, self.business_id, name=customer.name, phone=customer.phone)
        except CustomerAlreadyExistsError:
            raise OwnerAppointmentError("CUSTOMER_PHONE_ALREADY_EXISTS") from None

    def _booking_attempt(self, attempt_key):
        return repositories.get_owner_booking_attempt(self.connection, self.business_id, self.owner_user_id, attempt_key)

    def resolve_booking_attempt(self, attempt_key):
        # Serialize with both creation and replay. Closing an absent attempt
        # prevents a delayed original request from creating an appointment later.
        with transaction(self.connection):
            ensure_owner_booking_attempts(self.connection)
            previous = self._booking_attempt(attempt_key)
            if previous is None:
                repositories.create_owner_booking_attempt(self.connection, self.business_id, self.owner_user_id, attempt_key)
            elif previous["appointment_id"] is not None:
                detail, _ = self._detail(previous["appointment_id"])
                return {"saved": True, "appointment_id": detail["appointment_id"], "start_datetime": detail["start_datetime"]}
            return {"saved": False, "appointment_id": None, "start_datetime": None}

    def edit(self, appointment_id, data, expected_etag, prepare_response):
        with transaction(self.connection):
            current, etag, revision = self._detail(appointment_id, include_revision=True)
            if etag != expected_etag:
                raise OwnerAppointmentError("APPOINTMENT_VERSION_MISMATCH")
            old_start = datetime.fromisoformat(current["start_datetime"])
            if current["status"] != "BOOKED" or old_start <= datetime.now():
                raise OwnerAppointmentError("APPOINTMENT_NOT_EDITABLE")

            staff_id = data.staff_id if "staff_id" in data.model_fields_set else current["staff_id"]
            start = datetime.fromisoformat(data.start_datetime) if "start_datetime" in data.model_fields_set else old_start
            if staff_id == current["staff_id"] and start == old_start:
                return prepare_response(current, etag)

            self._validate_destination(staff_id, current["items"])
            duration = timedelta(minutes=current["total_duration_minutes"])
            if not current["items"] or old_start + duration != datetime.fromisoformat(current["end_datetime"]):
                raise BookingConfigurationError()
            AppointmentService(self.connection).validate_booking_policy(
                business_id=self.business_id, requested_start=start)
            end = start + duration
            if not AvailabilityEngine(self.connection).can_move_appointment(
                business_id=self.business_id, staff_id=staff_id, start=start, end=end,
                appointment_id=appointment_id,
            ):
                raise OwnerAppointmentError("APPOINTMENT_UNAVAILABLE")

            utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
            repositories.update_owner_appointment_schedule(
                self.connection, self.business_id, appointment_id, staff_id=staff_id,
                start=start.isoformat(), end=end.isoformat(), revision=next_revision(revision, utc_now),
                guest_now=datetime.now())
            return prepare_response(*self._detail(appointment_id))

    def change_status(self, appointment_id, status, expected_etag, prepare_response):
        with transaction(self.connection):
            current, etag, revision = self._detail(appointment_id, include_revision=True)
            if etag != expected_etag:
                raise OwnerAppointmentError("APPOINTMENT_VERSION_MISMATCH")
            if current["status"] != "BOOKED":
                raise OwnerAppointmentError("APPOINTMENT_STATUS_FINAL")

            start = datetime.fromisoformat(current["start_datetime"])
            now = datetime.now()
            eligible = (
                (status == "CANCELLED" and now < start)
                or (status == "COMPLETED" and now >= start)
                or (status == "NO_SHOW" and now - start >= NO_SHOW_GRACE)
            )
            if not eligible:
                raise OwnerAppointmentError("APPOINTMENT_STATUS_NOT_AVAILABLE")

            utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
            repositories.update_owner_appointment_status(
                self.connection, self.business_id, appointment_id, status=status,
                cancelled_at=utc_now.isoformat(sep=" ", timespec="microseconds") if status == "CANCELLED" else None,
                revision=next_revision(revision, utc_now), guest_now=datetime.now())
            return prepare_response(*self._detail(appointment_id))

    def cancellation_panel(self):
        with read_snapshot(self.connection):
            policy = cancellation_policy(self.connection, self.business_id)
            return {"cutoff_hours": policy.hours, "enabled": policy.enabled,
                    "notices": repositories.list_customer_cancellations(self.connection, self.business_id, limit=20),
                    "reschedule_notices": repositories.list_customer_reschedules(self.connection, self.business_id, limit=20)}

    def set_cancellation_cutoff(self, hours):
        with transaction(self.connection):
            repositories.update_cancellation_cutoff(self.connection, self.business_id, hours)

    def _validate_destination(self, staff_id, items):
        staff = repositories.get_staff(self.connection, self.business_id, staff_id)
        if not staff or not staff["is_active"]:
            raise OwnerAppointmentError("STAFF_NOT_FOUND")
        service_ids = list(dict.fromkeys(item["service_id"] for item in items))
        if len(repositories.get_services_by_ids(self.connection, self.business_id, service_ids)) != len(service_ids):
            raise OwnerAppointmentError("BOOKED_SERVICE_INACTIVE")
        if not AvailabilityEngine(self.connection).staff_supports_services(
            business_id=self.business_id, staff_id=staff_id, service_ids=service_ids,
        ):
            raise OwnerAppointmentError("SERVICE_NOT_SUPPORTED")

    def _with_items(self, rows):
        grouped = {row["appointment_id"]: [] for row in rows}
        for item in repositories.get_owner_appointment_items(self.connection, self.business_id, list(grouped)):
            grouped[item["appointment_id"]].append(ResolvedAppointmentItem(
                item["service_id"], item["service_name"], item["duration_minutes"], item["price"]))
        return [{**row, **item_summary(grouped[row["appointment_id"]])} for row in rows]
