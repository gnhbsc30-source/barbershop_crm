"""Development-only anonymous booking endpoints scoped to one public barber link."""

from contextlib import closing
from threading import Lock
from time import monotonic
from typing import Annotated
import re
import sqlite3
import unicodedata

from fastapi import APIRouter, Depends, Request
from pydantic import Field, field_validator
from starlette.concurrency import run_in_threadpool

from app.api.auth_dependencies import AuthHTTPError
from app.api.booking_dependencies import positive_query, query_keys, read_customer_body, require_customer_post
from app.api.auth_dependencies import require_authenticated_session
from app.api.customer_booking import booking_day
from app.api.customer_booking_models import Confirmation, SlotRequest, StrictModel, request_contract
from app.core import booking_clock
from app.core.tenant_slugs import public_business
from app.db import repositories
from app.db.database import open_development_database, read_snapshot
from app.services.appointments import AppointmentBookingError
from app.services.available_slots import available_slots
from app.services.booking_confirmation import BookingConfigurationError
from app.services.guest_booking import GuestBooking
from app.services.guest_view import MOBILE
from app.services.guest_claim import ClaimError, GuestClaim
from app.services.owner_setup import customer_booking_open

router = APIRouter(prefix="/api/v1/public/businesses/{slug}/barbers/{handle}/guest")
AttemptKey = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
_lock = Lock()
_limits = {"read": 120, "book": 12, "resolve": 24, "claim": 30,
           "view-link": 30, "view-challenge": 60, "view-session": 600, "view-reader": 60,
           "view-link-context": 10, "view-challenge-context": 10,
           "view-manage": 120, "view-manage-context": 20}
# The supported launcher is loopback-only. Bound anonymous work for the whole
# process; production needs its own distributed/per-client abuse controls.
_budget = {}


class Resolve(StrictModel):
    attempt_key: AttemptKey


class Book(SlotRequest):
    attempt_key: AttemptKey
    confirmation: Confirmation
    name: Annotated[str, Field(min_length=1, max_length=100)]
    phone: Annotated[str, Field(min_length=8, max_length=24)]

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip() or any(unicodedata.category(c).startswith("C") for c in value):
            raise ValueError("INVALID_NAME")
        return value.strip()

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, value):
        return normalized_phone(value)


def normalized_phone(value):
    if not re.fullmatch(r"\+?[0-9 ()-]+", value):
        raise ValueError("INVALID_PHONE")
    digits = re.sub(r"[^0-9]", "", value)
    if not 8 <= len(digits) <= 15:
        raise ValueError("INVALID_PHONE")
    return ("+" if value.startswith("+") else "") + digits


class ClaimStart(StrictModel):
    invitation: AttemptKey
    phone: Annotated[str, Field(min_length=8, max_length=24)]

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, value):
        return normalized_phone(value)


class ClaimVerify(StrictModel):
    invitation: AttemptKey
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$", min_length=6, max_length=6)]


class ClaimSignup(ClaimVerify):
    access_code: Annotated[str, Field(min_length=60, max_length=60)]


def admit(kind, *, scope=None):
    with _lock:
        now = monotonic()
        buckets = [(kind, kind)]
        if scope is not None:
            scoped_limit = 'view-reader' if kind == 'view-session' else kind + '-context'
            key = (scoped_limit, scope)
            if key not in _budget:
                # The stage-wide ceiling bounds new buckets per minute.
                for old, (since, _) in list(_budget.items()):
                    if isinstance(old, tuple) and now - since >= 60:
                        del _budget[old]
            buckets.append((key, scoped_limit))
        # Charge both budgets or neither. A noisy context must not exhaust the shared budget.
        charges = {}
        for key, limit in buckets:
            start, count = _budget.get(key, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            if count >= _limits[limit]:
                raise AuthHTTPError(429, "GUEST_BOOKING_BUSY",
                                    headers={"Retry-After": str(max(1, 60 - int(now-start)))})
            charges[key] = (start, count + 1)
        _budget.update(charges)


def write_headers(request):
    # Also requires exact same-origin via the development HTTP middleware.
    if request.headers.getlist("x-csrf-protection") != ["1"]:
        raise AuthHTTPError(403, "CSRF_FAILED")


def scoped(request, slug, handle, operation, *, mode="read"):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", handle) or int(handle) > 2**63-1:
        raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
    admit(mode)
    try:
        with closing(open_development_database(request.app.state.auth_database_path)) as connection:
            business = public_business(connection, request.app.state.tenant_slugs, slug)
            if business is None:
                raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
            service = GuestBooking(connection, business["id"], int(handle))

            def check_open():
                current = public_business(connection, request.app.state.tenant_slugs, slug)
                if current is None or not repositories.get_bookable_staff_identity(
                    connection, service.business_id, service.staff_id
                ):
                    raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
                if not customer_booking_open(connection, service.business_id, getattr(request.app.state, "setup_business_id", None)):
                    raise AuthHTTPError(409, "CUSTOMER_BOOKING_NOT_OPEN")
                settings = repositories.get_booking_business(connection, service.business_id)
                if not settings or not booking_clock.scheduling_clock_ready(settings["timezone"]):
                    raise AuthHTTPError(503, "BOOKING_CLOCK_CONFIGURATION_INVALID")

            if mode == "read":
                with read_snapshot(connection):
                    check_open()
                    return operation(service, check_open)
            if mode == "resolve" and not repositories.get_staff(connection, service.business_id, service.staff_id):
                raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
            return operation(service, check_open)
    except AppointmentBookingError as error:
        status = (404 if error.code == "STAFF_NOT_FOUND" else 409 if error.code in {
            "BOOKING_QUOTE_CHANGED", "APPOINTMENT_UNAVAILABLE", "GUEST_ATTEMPT_NOT_REUSABLE"} else 422)
        raise AuthHTTPError(status, error.code) from None
    except (BookingConfigurationError, sqlite3.OperationalError):
        raise AuthHTTPError(503, "BOOKING_SERVICE_UNAVAILABLE") from None


@router.get("/services")
def services(request: Request, slug: str, handle: str):
    query_keys(request)
    def catalog(service, _):
        rows = repositories.list_staff_booking_services(service.connection, service.business_id, service.staff_id)
        result = {"services": [{"service_id": row["id"], "name": row["name"]} for row in rows]}
        if getattr(request.app.state, "guest_mobile", None) is not None:
            result["synthetic_mobile"] = MOBILE
        return result
    return scoped(request, slug, handle, catalog)


@router.get("/slots")
def slots(request: Request, slug: str, handle: str):
    if len(request.scope["query_string"]) > 1024:
        raise AuthHTTPError(422, "INVALID_REQUEST")
    query_keys(request, allowed=("date", "service_id"), repeated=("service_id",))
    ids = [positive_query(value) for value in request.query_params.getlist("service_id")]
    if not 1 <= len(ids) <= 20 or len(ids) != len(set(ids)):
        raise AuthHTTPError(422, "INVALID_REQUEST")
    day = booking_day(request.query_params.get("date", ""))
    def schedule(service, _):
        terms = service.terms(ids)
        windows = available_slots(service, day, service.staff_id, ids, in_snapshot=True)
        return {**terms, "slots": windows["slots"]}
    return scoped(request, slug, handle, schedule)


@router.post("/booking", status_code=201, openapi_extra=request_contract(Book))
async def booking(request: Request, slug: str, handle: str):
    write_headers(request)
    data = await read_customer_body(
        request, Book, unique_members=True,
        field_error_codes={"name": "INVALID_GUEST_NAME", "phone": "INVALID_GUEST_PHONE"},
    )
    pilot = getattr(request.app.state, "guest_mobile", None) is not None
    if pilot and data.phone != MOBILE:
        raise AuthHTTPError(422, "INVALID_GUEST_PHONE")
    return await run_in_threadpool(scoped, request, slug, handle,
        lambda service, check: service.book(data, check, synthetic_view=pilot,
            offer_claim=service.business_id == request.app.state.registration_business_id), mode="book")


@router.post("/resolve", openapi_extra=request_contract(Resolve))
async def resolve(request: Request, slug: str, handle: str):
    write_headers(request)
    data = await read_customer_body(request, Resolve, unique_members=True)
    return await run_in_threadpool(scoped, request, slug, handle, lambda service, _: service.resolve_attempt(data), mode="resolve")


def claim_operation(request, slug, handle, data, operation):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", handle) or int(handle) > 2**63-1:
        raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
    business = request.app.state.registration_business_id
    if business is None:
        raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
    admit("claim")
    try:
        with closing(open_development_database(request.app.state.auth_database_path)) as connection:
            current = public_business(connection, request.app.state.tenant_slugs, slug)
            if not current or current["id"] != business:
                raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
            return operation(GuestClaim(connection, business, int(handle), data.invitation), business)
    except ClaimError as error:
        raise AuthHTTPError(409, error.code) from None
    except (BookingConfigurationError, sqlite3.OperationalError):
        raise AuthHTTPError(503, "BOOKING_SERVICE_UNAVAILABLE") from None


@router.post("/claim/challenge")
async def claim_challenge(request: Request, slug: str, handle: str):
    write_headers(request)
    data = await read_customer_body(request, ClaimStart, unique_members=True)
    # Intentional synthetic transport. It is unavailable unless the launcher
    # enabled a provisioned fixture salon. No SMS provider is configured.
    return await run_in_threadpool(claim_operation, request, slug, handle, data,
        lambda service, _: {"demo_code": service.start(data.phone)})


@router.post("/claim/signup")
async def claim_signup(request: Request, slug: str, handle: str):
    write_headers(request)
    data = await read_customer_body(request, ClaimSignup, unique_members=True)

    def finish(service, business):
        account_id = service.finish(data.code, credentials=data.access_code)
        # This non-secret reference identifies the expected principal after
        # verified signup; it is not a session or an access credential.
        return {"claimed": True, "account_subject": f"customer_account:{account_id}",
                "business_id": business}

    return await run_in_threadpool(claim_operation, request, slug, handle, data, finish)


@router.post("/claim/account")
async def claim_account(request: Request, slug: str, handle: str, context=Depends(require_customer_post)):
    data = await read_customer_body(request, ClaimVerify, unique_members=True)

    def finish(service, business):
        fresh = require_authenticated_session(request)
        if fresh != context or fresh.principal.business_id != business:
            raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
        account = int(fresh.principal.subject.split(":")[1])
        service.finish(data.code, account=(account, fresh.principal.customer_id, fresh.credential_fingerprint))
        return {"claimed": True}

    return await run_in_threadpool(claim_operation, request, slug, handle, data, finish)
