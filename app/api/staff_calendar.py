"""Development staff calendar and narrowly scoped standing-permission moves."""

from contextlib import closing
from datetime import datetime
import sqlite3

from fastapi import APIRouter, Depends, Request

from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from app.api.auth_dependencies import AuthHTTPError, require_staff, require_authenticated_session, require_csrf_session
from app.api.booking_dependencies import positive_query, query_keys, appointment_if_match, read_customer_body
from app.api.calendar_params import calendar_date, cursor_key, encode_cursor
from app.api.customer_booking import admit_slot_read, booking_day
from app.api.customer_booking_models import StrictModel, CustomerRescheduleRequest, RescheduleSlots, request_contract
from app.api.tenant_context import check_tenant_header
from app.core import booking_clock
from app.db import repositories
from app.db.database import open_development_database
from app.services.appointments import AppointmentBookingError
from app.services.booking_confirmation import BookingConfigurationError
from app.services.staff_moves import move, read_move_slots
from app.services.staff_calendar import StaffMembershipRequired, read_staff_calendar


router = APIRouter(prefix="/api/v1/staff")


class StaffCalendarEntry(StrictModel):
    appointment_id: int
    customer_name: str
    start_datetime: str
    end_datetime: str
    status: str
    service_names: list[str]
    move_version: str | None = None


class StaffCalendarPage(StrictModel):
    appointments: list[StaffCalendarEntry]
    next_cursor: str | None


@router.get("/appointments", response_model=StaffCalendarPage, response_model_exclude_unset=True)
def calendar(request: Request, context=Depends(require_staff)):
    query_keys(request, allowed=("from_date", "to_date_exclusive", "limit", "cursor"))
    query = request.query_params
    first, last = calendar_date(query.get("from_date")), calendar_date(query.get("to_date_exclusive"))
    limit = positive_query(query.get("limit", "100"))
    if not 1 <= (last - first).days <= 31 or limit > 100:
        raise AuthHTTPError(422, "INVALID_REQUEST")
    principal = context.principal
    start, end = first.isoformat() + "T00:00:00", last.isoformat() + "T00:00:00"
    scope = ["staff", principal.business_id, principal.staff_user_id, principal.staff_id, start, end]
    after = cursor_key(query["cursor"], scope) if "cursor" in query else None

    try:
        with closing(open_development_database(request.app.state.auth_database_path)) as connection:
            check_tenant_header(request, connection, principal)
            business = repositories.get_booking_business(connection, principal.business_id)
            rows, key = read_staff_calendar(
                connection, business_id=principal.business_id, user_id=principal.staff_user_id,
                expected_staff_id=principal.staff_id, start=start, end=end, limit=limit, after=after,
                clock_ready=bool(business and booking_clock.scheduling_clock_ready(business["timezone"])),
            )
    except StaffMembershipRequired:
        raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True) from None
    return {"appointments": rows, "next_cursor": encode_cursor(scope, key) if key else None}


def staff_mutation(context=Depends(require_csrf_session)):
    return require_staff(context)


def _execute(request, context, op):
    try:
        fresh = require_staff(require_authenticated_session(request))
        if fresh != context:
            raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True)
        with closing(open_development_database(request.app.state.auth_database_path)) as connection:
            principal = fresh.principal
            check_tenant_header(request, connection, principal)
            business = repositories.get_booking_business(connection, principal.business_id)
            if not business or not booking_clock.scheduling_clock_ready(business["timezone"]):
                raise AuthHTTPError(503, "BOOKING_CLOCK_CONFIGURATION_INVALID")
            return op(connection, principal)
    except StaffMembershipRequired:
        raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True) from None
    except BookingConfigurationError:
        raise AuthHTTPError(503, "BOOKING_CONFIGURATION_INVALID") from None
    except AppointmentBookingError as error:
        statuses = {
            "STAFF_MOVE_NOT_ALLOWED": 403, "APPOINTMENT_NOT_FOUND": 404, "APPOINTMENT_VERSION_MISMATCH": 412,
            "APPOINTMENT_NOT_EDITABLE": 409, "RESCHEDULE_UNCHANGED": 409, "APPOINTMENT_UNAVAILABLE": 409,
            "BOOKED_SERVICE_INACTIVE": 409,
        }
        raise AuthHTTPError(statuses.get(error.code, 422), error.code) from None
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise AuthHTTPError(503, "BOOKING_SERVICE_UNAVAILABLE", headers={"Retry-After": "1"}) from None
        raise AuthHTTPError(500, "INTERNAL_ERROR") from None


@router.get("/appointments/{appointment_id}/move-slots", response_model=RescheduleSlots)
def move_slots(appointment_id: str, request: Request, context=Depends(require_staff)):
    if len(request.scope["query_string"]) > 64:
        raise AuthHTTPError(422, "INVALID_REQUEST")
    query_keys(request, allowed=("date",))
    day = booking_day(request.query_params.get("date", ""))
    identifier, version = positive_query(appointment_id), appointment_if_match(request)
    return _execute(request, context, lambda db, principal: admit_slot_read(
        request, lambda: read_move_slots(db, principal, identifier, version, day)))


@router.patch("/appointments/{appointment_id}/move", status_code=204,
              openapi_extra=request_contract(CustomerRescheduleRequest))
async def move_appointment(appointment_id: str, request: Request, context=Depends(staff_mutation)):
    query_keys(request)
    identifier, version = positive_query(appointment_id), appointment_if_match(request)
    body = await read_customer_body(request, CustomerRescheduleRequest, unique_members=True)
    start = datetime.fromisoformat(body.start_datetime)
    await run_in_threadpool(_execute, request, context,
                            lambda db, principal: move(db, principal, identifier, version, start))
    return Response(status_code=204)
