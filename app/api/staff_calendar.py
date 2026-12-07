"""Development-only, authenticated, read-only personal staff calendar."""

from contextlib import closing

from fastapi import APIRouter, Depends, Request

from app.api.auth_dependencies import AuthHTTPError, require_staff
from app.api.booking_dependencies import positive_query, query_keys
from app.api.calendar_params import calendar_date, cursor_key, encode_cursor
from app.api.customer_booking_models import StrictModel
from app.api.tenant_context import check_tenant_header
from app.db.database import open_development_database
from app.services.staff_calendar import StaffMembershipRequired, read_staff_calendar


router = APIRouter(prefix="/api/v1/staff")


class StaffCalendarEntry(StrictModel):
    appointment_id: int
    customer_name: str
    start_datetime: str
    end_datetime: str
    status: str
    service_names: list[str]


class StaffCalendarPage(StrictModel):
    appointments: list[StaffCalendarEntry]
    next_cursor: str | None


@router.get("/appointments", response_model=StaffCalendarPage)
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
            rows, key = read_staff_calendar(
                connection, business_id=principal.business_id, user_id=principal.staff_user_id,
                expected_staff_id=principal.staff_id, start=start, end=end, limit=limit, after=after,
            )
    except StaffMembershipRequired:
        raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True) from None
    return {"appointments": rows, "next_cursor": encode_cursor(scope, key) if key else None}
