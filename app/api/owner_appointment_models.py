"""Owner API response and input contracts."""

import re
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from app.services.customer_cancellation import MAX_CUTOFF_HOURS
from app.api.customer_booking_models import (
    Confirmation, PositiveID, PriceSummary, QuoteView, SlotRequest, StrictModel,
)


class CalendarAppointment(QuoteView):
    appointment_id: PositiveID
    customer_id: PositiveID
    customer_name: str
    status: Literal["BOOKED", "COMPLETED", "CANCELLED", "NO_SHOW"]


class AppointmentDetail(CalendarAppointment):
    notes: str | None
    customer_phone: str | None


def validated_phone(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"\+?[0-9]{7,15}", value) is None:
        raise ValueError("INVALID_PHONE")
    return value


class ExistingCustomer(StrictModel):
    type: Literal["EXISTING"]
    customer_id: PositiveID


class NewCustomer(StrictModel):
    type: Literal["NEW"]
    name: str
    phone: str = Field(default=None)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        value = value.strip()
        if not 1 <= len(value) <= 100:
            raise ValueError("INVALID_NAME")
        return value

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value):
        return validated_phone(value)


class OwnerSlot(SlotRequest):
    staff_id: PositiveID


class OwnerBooking(OwnerSlot):
    customer: Annotated[ExistingCustomer | NewCustomer, Field(discriminator="type")]
    confirmation: Confirmation
    notes: Annotated[str | None, Field(max_length=2000)] = None


class CustomerChoice(StrictModel):
    customer_id: PositiveID
    name: str
    phone: str | None


class CustomerPage(StrictModel):
    customers: list[CustomerChoice]
    next_after_id: PositiveID | None


class BookingService(StrictModel):
    service_id: PositiveID
    name: str


class BookingStaff(StrictModel):
    staff_id: PositiveID
    staff_name: str
    quote: PriceSummary | None = None


class BookingOptions(StrictModel):
    services: list[BookingService]
    staff: list[BookingStaff]


class ConfirmableSlot(StrictModel):
    staff_id: PositiveID
    start_datetime: str
    end_datetime: str
    confirmation: Confirmation


class SlotQuote(StrictModel):
    available: bool
    reason: str | None
    quote: ConfirmableSlot | None


class OwnerAppointmentEdit(StrictModel):
    staff_id: PositiveID | None = None
    start_datetime: str | None = None

    @field_validator("start_datetime")
    @classmethod
    def local_start(cls, value):
        return SlotRequest.local_datetime(value) if value is not None else None

    @model_validator(mode="after")
    def valid_patch(self):
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("INVALID_PATCH")
        return self


class OwnerAppointmentStatus(StrictModel):
    status: Literal["CANCELLED", "COMPLETED", "NO_SHOW"]


class BookingAttemptResolution(StrictModel):
    saved: bool
    appointment_id: PositiveID | None
    start_datetime: str | None


class CancellationNotice(StrictModel):
    appointment_id: PositiveID
    start_datetime: str
    cancelled_at: str


class RescheduleNotice(StrictModel):
    notice_id: PositiveID
    appointment_id: PositiveID
    staff_id: PositiveID
    previous_start: str
    previous_end: str
    new_start: str
    new_end: str


class OwnerCancellationSettings(StrictModel):
    cutoff_hours: Annotated[int, Field(ge=0, le=MAX_CUTOFF_HOURS)]


class OwnerCancellationPanel(OwnerCancellationSettings):
    enabled: bool
    notices: list[CancellationNotice]
    reschedule_notices: list[RescheduleNotice]
