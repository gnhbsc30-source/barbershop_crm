"""Guest booking orchestration. A phone number is contact data, never identity."""

from datetime import datetime
from hashlib import sha256
import json

from app.db import repositories
from app.db.database import ensure_guest_booking_attempts, transaction
from app.services.appointments import AppointmentBookingError, AppointmentService
from app.services.customer_booking import item_summary
from app.services.guest_claim import issue_invitation
from app.services import guest_view


class GuestBooking:
    def __init__(self, connection, business_id, staff_id):
        self.connection = connection
        self.business_id = business_id
        self.staff_id = staff_id
        self.appointments = AppointmentService(connection)

    def terms(self, service_ids):
        return item_summary(self.appointments.resolve_staff_services(
            business_id=self.business_id, staff_id=self.staff_id, service_ids=service_ids))

    def _attempt(self, key):
        # Store the hash of the browser capability, not the capability itself.
        ensure_guest_booking_attempts(self.connection)
        scope = (self.business_id, self.staff_id, sha256(key.encode("ascii")).hexdigest())
        previous = repositories.get_guest_booking_attempt(self.connection, *scope)
        return scope, previous

    def resolve_attempt(self, data):
        # Serialize with booking so a delayed request cannot commit after "not saved".
        with transaction(self.connection):
            scope, previous = self._attempt(data.attempt_key)
            if previous is None:
                repositories.create_guest_booking_attempt(self.connection, *scope)
            return {"start_datetime": previous["start_datetime"] if previous else None}

    def book(self, data, check_open, *, offer_claim=False, synthetic_view=False):
        start = datetime.fromisoformat(data.start_datetime).isoformat()
        payload = data.model_dump(mode="json", exclude={"attempt_key"})
        payload["start_datetime"] = start
        # Include the capability so the low-entropy contact fields cannot be
        # guessed from the saved digest and public appointment details alone.
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        digest = sha256((data.attempt_key + encoded).encode()).hexdigest()
        with transaction(self.connection):
            if not repositories.get_staff(self.connection, self.business_id, self.staff_id):
                raise AppointmentBookingError("STAFF_NOT_FOUND")
            scope, previous = self._attempt(data.attempt_key)
            if previous is not None:
                if previous["request_digest"] != digest:
                    raise AppointmentBookingError("GUEST_ATTEMPT_NOT_REUSABLE")
                return {"start_datetime": previous["start_datetime"]}
            check_open()
            # No match or conflict response based on someone else's phone.
            customer_id = repositories.create_customer(
                self.connection, self.business_id, name=data.name, phone=data.phone, customer_type="GUEST")
            result = self.appointments._book_in_transaction(
                business_id=self.business_id, customer_id=customer_id, staff_id=self.staff_id,
                start_datetime=start, service_ids=data.service_ids, notes=None,
                confirmation=data.confirmation.domain(), before_commit=None, require_active_customer=True)
            repositories.create_guest_booking_attempt(
                self.connection, *scope, request_digest=digest, start_datetime=result.start_datetime)
            receipt = {"start_datetime": result.start_datetime}
            if synthetic_view:
                receipt["synthetic_view_link"] = guest_view.issue(
                    self.connection, self.business_id, result.appointment_id, customer_id, data.phone)
            elif offer_claim:
                receipt["claim_invitation"] = issue_invitation(
                    self.connection, self.business_id, self.staff_id, result.appointment_id, customer_id)
            return receipt
