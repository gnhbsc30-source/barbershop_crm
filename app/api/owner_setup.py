"""Tenant-scoped owner setup HTTP boundary."""

from contextlib import closing
import sqlite3

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.api.auth_dependencies import AuthHTTPError, require_authenticated_session, require_owner, require_csrf_session
from app.api.booking_dependencies import query_keys, read_customer_body
from app.api.tenant_context import check_tenant_header
from app.core import booking_clock
from app.db import database, repositories
from app.services.availability import ScheduleBudgetExceeded
from app.services.booking_confirmation import BookingConfigurationError
from app.services.owner_setup import DraftWrite, OwnerSetup, Publish, SetupError, StopStaffBookings

router = APIRouter(prefix="/api/v1/owner")


def csrf_owner(context=Depends(require_csrf_session)):
    return require_owner(context)


def execute(request, context, action, *, scheduling=False):
    fresh = require_owner(require_authenticated_session(request))
    if fresh != context:
        raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True)
    try:
        with closing(database.open_development_database(request.app.state.auth_database_path)) as connection:
            check_tenant_header(request, connection, fresh.principal)
            business = fresh.principal.business_id
            if scheduling:
                row = repositories.get_booking_business(connection, business)
                if not row or not booking_clock.scheduling_clock_ready(row["timezone"]):
                    raise AuthHTTPError(503, "BOOKING_CLOCK_CONFIGURATION_INVALID")
            departure_supported = bool(getattr(request.app.state, 'staff_email', None) and
                getattr(request.app.state, 'first_owner_database', None) and
                connection.execute('SELECT 1 FROM synthetic_owners WHERE business_id=?', (business,)).fetchone())
            return action(OwnerSetup(connection, business, getattr(request.app.state, "setup_business_id", None),
                                     departure_supported=departure_supported))
    except SetupError as error:
        return JSONResponse({"error": {"code": error.code}, "conflicts": error.conflicts}, status_code=409)
    except (BookingConfigurationError, ScheduleBudgetExceeded):
        raise AuthHTTPError(503, "SETUP_SCHEDULE_UNAVAILABLE") from None
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise AuthHTTPError(503, "SETUP_BUSY", headers={"Retry-After": "1"}) from None
        raise AuthHTTPError(500, "INTERNAL_ERROR") from None


@router.get("/setup")
def view_setup(request: Request, context=Depends(require_owner)):
    query_keys(request)
    return execute(request, context, lambda setup: setup.view())


@router.patch("/setup")
async def save_setup(request: Request, context=Depends(csrf_owner)):
    draft = await read_customer_body(request, DraftWrite, unique_members=True)
    return await run_in_threadpool(execute, request, context, lambda setup: setup.save(draft))


@router.post("/setup/publish")
async def publish_setup(request: Request, context=Depends(csrf_owner)):
    publish = await read_customer_body(request, Publish, unique_members=True)
    return await run_in_threadpool(execute, request, context, lambda setup: setup.publish(publish), scheduling=publish.action != "pause")


@router.post("/setup/staff/{staff_id}/stop-bookings")
async def stop_staff_bookings(request: Request, staff_id: int, context=Depends(csrf_owner)):
    data = await read_customer_body(request, StopStaffBookings, unique_members=True)
    if not 0 < staff_id <= 2**63 - 1:
        raise AuthHTTPError(404, "NOT_FOUND")
    return await run_in_threadpool(execute, request, context,
                                   lambda setup: setup.stop_staff_bookings(staff_id, data))
