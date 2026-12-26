"""Owner setup business rules. The booking engine remains authoritative."""

from datetime import datetime, timedelta
import json
import re
from typing import Annotated, Literal
import unicodedata

from pydantic import ValidationError, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.db import database, owner_setup as store, repositories, staff_invites
from app.services import customer_cancellation
from app.services.appointments import AppointmentService
from app.services.booking_confirmation import effective_service_terms, format_cents, real_to_cents
from app.services.availability import AvailabilityEngine
from app.services.available_slots import daily_slot_bounds, slots_for_booked_duration


class SetupError(ValueError):
    def __init__(self, code, conflicts=()):
        self.code = code
        self.conflicts = list(conflicts)


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


Key = Annotated[str, Field(pattern=r"^(?:[1-9][0-9]{0,18}|new-[a-z0-9]{1,32})$")]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Hour = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]


class Span(Strict):
    day: int = Field(ge=0, le=6)
    start: Hour
    end: Hour

    @model_validator(mode="after")
    def chronological(self):
        if self.start >= self.end:
            raise ValueError("Hours must start before they end")
        return self


class Staff(Strict):
    key: Key
    name: Name
    active: bool
    hours: list[Span] = Field(max_length=7)
    breaks: list[Span] = Field(max_length=21)


class Service(Strict):
    key: Key
    name: Name
    duration: int = Field(ge=1, le=720)
    cents: int = Field(ge=0, le=10_000_000)
    active: bool
    staff: list[Key] = Field(max_length=12)


class Block(Strict):
    staff: Key | None
    start: str
    end: str
    reason: str = Field(max_length=120)

    @field_validator("start", "end")
    @classmethod
    def wall_time(cls, value):
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?", value):
            raise ValueError("Invalid local date-time")
        parsed = datetime.fromisoformat(value)
        if not 2000 <= parsed.year < 9998:
            raise ValueError("Invalid date")
        return parsed.isoformat()

    @model_validator(mode="after")
    def chronological(self):
        if self.start >= self.end:
            raise ValueError("Block must start before it ends")
        return self


class Configuration(Strict):
    name: str = Field(max_length=120)
    phone: str = Field(max_length=24)
    hours: list[Span] = Field(max_length=7)
    staff: list[Staff] = Field(max_length=12)
    services: list[Service] = Field(max_length=20)
    blocks: list[Block] = Field(max_length=30)

    @model_validator(mode="after")
    def validate_structure(self):
        def unique(values):
            if len(values) != len(set(values)):
                raise ValueError("Repeated setup entry")
        unique([row.key for row in self.staff])
        unique([row.key for row in self.services])
        unique([row.name.casefold() for row in self.services])
        unique([row.day for row in self.hours])
        staff_keys = {row.key for row in self.staff}
        labels = [self.name, self.phone, *(r.name for r in self.staff),
                  *(r.name for r in self.services), *(r.reason for r in self.blocks)]
        if any(unicodedata.category(char) in {"Cc", "Cf"} for label in labels for char in label):
            raise ValueError("Unsupported control character")
        for row in self.staff:
            unique([h.day for h in row.hours])
            unique([(b.day, b.start, b.end) for b in row.breaks])
        for row in self.services:
            unique(row.staff)
            if not set(row.staff) <= staff_keys:
                raise ValueError("Unknown staff")
        if any(b.staff is not None and b.staff not in staff_keys for b in self.blocks):
            raise ValueError("Unknown staff")
        if self.phone and (not re.fullmatch(r"\+?[0-9 ()-]+", self.phone)
                           or not 7 <= sum(c.isdigit() for c in self.phone) <= 15):
            raise ValueError("Invalid contact phone")
        return self


class DraftWrite(Strict):
    revision: int = Field(ge=0, lt=2**53 - 1)
    configuration: Configuration


class StopStaffBookings(Strict):
    end_work: bool = False
    revision: int = Field(ge=0, lt=2**53 - 1)
    confirm: bool


class Publish(Strict):
    action: Literal["apply", "open", "pause"] = "apply"
    revision: int = Field(ge=0, lt=2**53 - 1)
    confirm: bool


def _requires_apply(row, business_id, closed_business_id):
    managed = business_id == closed_business_id or bool(row and row["first_opening"])
    return managed and not (row and row["published_snapshot"])


def customer_booking_open(connection, business_id, closed_business_id):
    if database.inspection_mode.get():
        return False
    # Legacy rows retain their prior public state until the first explicit write.
    enabled = store.booking_open(connection, business_id)
    if enabled is not None:
        return enabled
    row = store.read_setup(connection, business_id)
    return not _requires_apply(row, business_id, closed_business_id)


class OwnerSetup:
    def __init__(self, connection, business_id, closed_business_id, *, departure_supported=False):
        self.db = connection
        self.business = business_id
        self.closed_business = closed_business_id
        self.departure_supported = departure_supported
        self.appointments = AppointmentService(connection)

    def _effective_overrides(self, config):
        staff = {row["key"] for row in config["staff"] if row["active"]}
        services = {row["key"]: row for row in config["services"] if row["active"]}
        values = []
        for override in store.overrides(self.db, self.business):
            staff_key = str(override["staff_id"])
            service_key = str(override["service_id"])
            service = services.get(service_key)
            if staff_key not in staff or service is None or staff_key not in service["staff"]:
                continue
            duration, price = effective_service_terms(
                service["duration"], service["cents"] / 100, override["duration_minutes"], override["price"],
            )
            values.append({"staff_key": staff_key, "service_key": service_key,
                           "duration_minutes": duration, "price": format_cents(real_to_cents(price))})
        return values

    def _view(self):
        row = store.read_setup(self.db, self.business)
        settings = repositories.get_business_settings(self.db, self.business) or {}
        cancellation = customer_cancellation.cancellation_policy(self.db, self.business)
        config = json.loads(row["draft"]) if row else store.configuration(self.db, self.business)
        return {
            "revision": row["revision"] if row else 0,
            "departure_supported": self.departure_supported,
            "live_bookable_staff_keys": store.active_staff_keys(self.db, self.business),
            "booking_stop_supported_staff_keys": store.booking_stop_supported_staff_keys(
                self.db, self.business, separated_membership=self.departure_supported),
            "configuration": config,
            "effective_overrides": self._effective_overrides(config),
            "requires_apply": _requires_apply(row, self.business, self.closed_business),
            "open": customer_booking_open(self.db, self.business, self.closed_business),
            "policy": {
                "booking_window_months": settings.get("booking_window_months", 3),
                "cancellation_cutoff_hours": cancellation.hours,
                "allow_customer_cancel": cancellation.enabled,
                # Rescheduling uses the same cutoff but not the cancellation flag
                # or the legacy allow_customer_reschedule setting.
                "rescheduling_cutoff_hours": cancellation.hours,
            },
        }

    def view(self):
        with database.read_snapshot(self.db):
            return self._view()

    def _check_references(self, config):
        live = store.configuration(self.db, self.business)
        for old, updated in [(live["staff"], config.staff), (live["services"], config.services)]:
            if {str(row["key"]) for row in old} != {row.key for row in updated if row.key.isdecimal()}:
                raise SetupError("SETUP_UNKNOWN_OR_MISSING_RECORD")

    def save(self, data):
        with database.transaction(self.db):
            row = store.read_setup(self.db, self.business)
            if data.revision != (row["revision"] if row else 0):
                raise SetupError("SETUP_REVISION_CHANGED")
            self._check_references(data.configuration)
            previous = json.loads(row["published_snapshot"]) if row and row["published_snapshot"] else None
            store.save(self.db, self.business, data.revision + 1, data.configuration.model_dump(), previous,
                       first_opening=self.business == self.closed_business or bool(row and row["first_opening"]))
            return self._view()

    def _existing_appointments(self, now):
        rows = self.db.execute("""
            SELECT id,staff_id,start_datetime,end_datetime FROM appointments
            WHERE business_id=? AND status='BOOKED' AND end_datetime>?
            ORDER BY start_datetime,id LIMIT 501
        """, (self.business, now.isoformat())).fetchall()
        if len(rows) > 500:
            raise SetupError("SETUP_REVIEW_LIMIT")
        return rows

    def _outside_hours(self, rows):
        engine = AvailabilityEngine(self.db)
        outside, schedule = {}, {}
        for row in rows:
            start, end = (datetime.fromisoformat(row[key]) for key in ("start_datetime", "end_datetime"))
            key = row["staff_id"], start.date()
            if key not in schedule:
                schedule[key] = engine.get_staff_schedule_windows(self.business, *key, row_budget=4096)
            if not any(a <= start and end <= b for a, b in schedule[key]):
                outside[row["id"]] = start.isoformat()
        return outside

    def _has_slot(self, now, latest):
        # Only shortest eligible item per staff is needed to prove a single bookable slot.
        staff = self.db.execute("""
            SELECT ss.staff_id, min(coalesce(ss.duration_minutes,s.default_duration_minutes)) AS duration
            FROM staff_services ss JOIN staff st ON st.business_id=ss.business_id AND st.id=ss.staff_id
            JOIN services s ON s.business_id=ss.business_id AND s.id=ss.service_id
            WHERE ss.business_id=? AND ss.is_active=1 AND st.is_active=1 AND s.is_active=1
            GROUP BY ss.staff_id
        """, (self.business,)).fetchall()
        if not staff:
            return False
        day = now.date()
        # The supported launch configuration is for the first three calendar months.
        while day <= min(latest.date(), now.date() + timedelta(days=93)):
            bounds = daily_slot_bounds(self.appointments, self.business, day)
            if any(slots_for_booked_duration(self.appointments, self.business, day, row["staff_id"],
                                             row["duration"], bounds)[1] for row in staff):
                return True
            day += timedelta(days=1)
        return False

    def stop_staff_bookings(self, staff_id, data):
        """Stop a live card, not a staff account. Last-card closure is atomic."""
        if not data.confirm:
            raise SetupError("SETUP_CONFIRMATION_REQUIRED")
        with database.transaction(self.db):
            row = store.read_setup(self.db, self.business)
            if data.revision != (row["revision"] if row else 0):
                raise SetupError("SETUP_REVISION_CHANGED")
            if _requires_apply(row, self.business, self.closed_business):
                raise SetupError("SETUP_APPLY_REQUIRED")
            was_open = customer_booking_open(self.db, self.business, self.closed_business)
            if data.end_work:
                if not self.departure_supported or not store.staff_exists(self.db, self.business, staff_id):
                    raise SetupError("SETUP_STAFF_NOT_ACTIVE")
                # Existing account-block primitive only targets STAFF role, so a
                # bookable owner retains the owner login. Consume pending invites
                # too, so a later explicit return cannot revive an old invitation.
                staff_invites.block_access(self.db, self.business, staff_id)
                staff_invites.consume_card(self.db, self.business, staff_id)
                store.stop_staff_bookings(self.db, self.business, staff_id)
            else:
                if str(staff_id) not in store.active_staff_keys(self.db, self.business):
                    raise SetupError("SETUP_STAFF_NOT_ACTIVE")
                if str(staff_id) not in store.booking_stop_supported_staff_keys(
                        self.db, self.business, separated_membership=self.departure_supported):
                    # Legacy STAFF identity still depends on card.is_active.
                    # Never present a booking-only action that revokes login.
                    raise SetupError("SETUP_STAFF_BOOKING_STOP_REQUIRES_SEPARATE_MEMBERSHIP")
                if not store.stop_staff_bookings(self.db, self.business, staff_id):
                    raise SetupError("SETUP_STAFF_NOT_ACTIVE")
            # A draft may contain unrelated unpublished changes. Preserve them,
            # but never leave a stopped card active in that saved draft.
            draft = json.loads(row["draft"]) if row else store.configuration(self.db, self.business)
            for member in draft["staff"]:
                if member["key"] == str(staff_id):
                    member["active"] = False
            store.save(self.db, self.business, data.revision + 1, draft,
                       store.managed_snapshot(self.db, self.business),
                       first_opening=bool(row and row["first_opening"]))
            # Count actual canonical cards after the write, under the same
            # BEGIN IMMEDIATE lock. Drafts, blocked accounts and full schedules
            # do not determine this gate; adding a card cannot reopen it.
            store.set_booking_open(self.db, self.business,
                                   was_open and store.has_active_staff(self.db, self.business))
            return self._view()

    def publish(self, data):
        if not data.confirm:
            raise SetupError("SETUP_CONFIRMATION_REQUIRED")
        with database.transaction(self.db):
            row = store.read_setup(self.db, self.business)
            if data.revision != (row["revision"] if row else 0):
                raise SetupError("SETUP_REVISION_CHANGED")
            was_open = customer_booking_open(self.db, self.business, self.closed_business)
            if data.action != "apply":
                opening = data.action == "open"
                if opening == was_open:
                    raise SetupError("SETUP_REVISION_CHANGED")
                if opening:
                    self._validate_opening(row)
                if row:
                    self.db.execute("UPDATE owner_setup SET revision=revision+1 WHERE business_id=?", (self.business,))
                else:
                    store.save(self.db, self.business, 1, store.configuration(self.db, self.business),
                               None, first_opening=False)
                store.set_booking_open(self.db, self.business, opening)
                return self._view()
            if not row:
                raise SetupError("SETUP_REVISION_CHANGED")
            config = Configuration.model_validate_json(row["draft"])
            self._check_references(config)
            if not config.name or not config.phone:
                raise SetupError("SETUP_NAME_AND_PHONE_REQUIRED")
            now, _, latest = self.appointments.booking_policy_bounds(self.business)
            appointments = self._existing_appointments(now)
            before = self._outside_hours(appointments)
            store.apply(self.db, self.business, config)
            conflicts = [start for appointment, start in self._outside_hours(appointments).items()
                         if appointment not in before]
            if conflicts:
                raise SetupError("SETUP_SCHEDULE_CONFLICT", conflicts[:10])
            if not self._has_slot(now, latest):
                raise SetupError("SETUP_NO_BOOKABLE_TIME")
            store.save(self.db, self.business, data.revision + 1, store.configuration(self.db, self.business),
                       store.managed_snapshot(self.db, self.business), first_opening=bool(row["first_opening"]))
            store.set_booking_open(self.db, self.business, was_open)
            return self._view()

    def _validate_opening(self, row):
        # Validate canonical settings, never silently activate a later draft.
        if _requires_apply(row, self.business, self.closed_business):
            raise SetupError("SETUP_APPLY_REQUIRED")
        try:
            live = Configuration.model_validate(store.configuration(self.db, self.business))
        except ValidationError:
            raise SetupError("SETUP_APPLY_REQUIRED") from None
        if not live.name or not live.phone:
            raise SetupError("SETUP_NAME_AND_PHONE_REQUIRED")
        now, _, latest = self.appointments.booking_policy_bounds(self.business)
        if not self._has_slot(now, latest):
            raise SetupError("SETUP_NO_BOOKABLE_TIME")
