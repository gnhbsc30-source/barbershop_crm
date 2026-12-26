"""Mounted exclusively by the opt-in temporary launcher."""
from contextlib import closing
from datetime import date
import sqlite3
import re

from fastapi import APIRouter, Request, Response
from pydantic import Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from app.api.auth_dependencies import AuthHTTPError
from app.api.booking_dependencies import read_customer_body, appointment_if_match
from app.api.customer_booking_models import StrictModel, CustomerCancellationRequest, CustomerRescheduleRequest
from app.api.guest_booking import AttemptKey, admit, write_headers
from app.api.web import WEB_BUILD
from app.db.database import open_development_database
from app.services.guest_view import RETRY_CODE, THROTTLED, RESEND_SECONDS, GuestManagementDenied, digest, operate
from app.services import guest_management
from app.services.appointments import AppointmentBookingError
from app.services.booking_confirmation import BookingConfigurationError

router = APIRouter()
PREFIX = '/api/v1/guest-view'
COOKIE = 'synthetic_guest_view'
CHALLENGE_COOKIE = 'synthetic_guest_challenge'


class Start(StrictModel):
    link: AttemptKey


class Verify(StrictModel):
    code: str = Field(pattern=r'^[0-9]{6}$', min_length=6, max_length=6)


class View(StrictModel):
    pass


class Slots(StrictModel):
    date: str = Field(pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$', min_length=10, max_length=10)

    @field_validator('date')
    @classmethod
    def valid_day(cls, value):
        date.fromisoformat(value)
        return value


@router.get('/guest-view')
def shell():
    return FileResponse(WEB_BUILD / 'index.html', media_type='text/html')


def run(request, response, stage, data, action=None, version=None):
    state = request.app.state
    csrf = ''
    def cookie(name):
        values = [part.partition('=')[2] for line in request.headers.getlist('cookie')
                  for part in line.split(';') if part.partition('=')[0].strip() == name]
        if len(values) > 1 or (values and not re.fullmatch('[0-9a-f]{64}', values[0])):
            raise AuthHTTPError(403, 'GUEST_VIEW_DENIED')
        return values[0] if values else None

    session = cookie(COOKIE)
    challenge = cookie(CHALLENGE_COOKIE)
    # A request-code response must never overwrite the active session cookie.
    # The predecessor is used only for hashed browser-family serialization.
    previous = session or challenge
    if stage == 'link':
        token = data.link
    else:
        current = challenge if stage == 'challenge' else session
        proofs = request.headers.getlist('x-csrf-token')
        if not current or len(proofs) != 1 or not re.fullmatch('[0-9a-f]{64}', proofs[0]):
            raise AuthHTTPError(403, 'GUEST_VIEW_DENIED')
        token, csrf = current, proofs[0]
    admit('view-manage' if action else 'view-' + stage, scope=digest(token))
    management = (lambda db, grant, authorize: guest_management.execute(
        db, grant, authorize, action, data, version)) if action else None
    try:
        with closing(open_development_database(state.auth_database_path)) as db:
            result = operate(db, stage, token, csrf=csrf, code=getattr(data, 'code', ''),
                             previous=previous, previous_session=session, deliver=state.guest_mobile,
                             management=management)
    except GuestManagementDenied:
        raise AuthHTTPError(403, 'GUEST_VIEW_DENIED') from None
    except BookingConfigurationError:
        if not action:
            raise
        raise AuthHTTPError(503, 'BOOKING_CONFIGURATION_INVALID') from None
    except AppointmentBookingError as error:
        if not action:
            raise
        code = error.code
        # Only scoped management conflicts, never a foreign identifier.
        if code == 'APPOINTMENT_VERSION_MISMATCH':
            status = 412
        elif code in ('APPOINTMENT_UNAVAILABLE', 'CUSTOMER_CANCELLATION_CLOSED',
                      'CUSTOMER_RESCHEDULING_CLOSED', 'BOOKED_SERVICE_INACTIVE',
                      'STAFF_NOT_FOUND', 'APPOINTMENT_STATUS_FINAL'):
            status = 409
        elif code == 'APPOINTMENT_NOT_FOUND':
            raise AuthHTTPError(403, 'GUEST_VIEW_DENIED') from None
        else:
            status = 422
        raise AuthHTTPError(status, code) from None
    except sqlite3.OperationalError:
        if not action:
            raise
        raise AuthHTTPError(503, 'BOOKING_SERVICE_UNAVAILABLE') from None
    if result is THROTTLED:
        raise AuthHTTPError(429, 'GUEST_VIEW_BUSY', headers={'Retry-After': str(RESEND_SECONDS)})
    if result is RETRY_CODE:
        raise AuthHTTPError(403, 'GUEST_CODE_RETRY')
    if not result:
        raise AuthHTTPError(403, 'GUEST_VIEW_DENIED')
    if stage == 'session':
        milliseconds, visit = result
        if milliseconds > 0:
            response.headers['X-View-TTL-Ms'] = str(milliseconds)
        return visit
    cookie, proof = result
    response.set_cookie(CHALLENGE_COOKIE if stage == 'link' else COOKIE, cookie,
                        path=PREFIX, httponly=True, samesite='strict',
                        secure=request.url.scheme == 'https')
    return {'synthetic': True, 'csrf_token': proof}


@router.post(PREFIX + '/start')
async def start(request: Request, response: Response):
    write_headers(request)
    data = await read_customer_body(request, Start, unique_members=True)
    return await run_in_threadpool(run, request, response, 'link', data)


@router.post(PREFIX + '/verify')
async def verify(request: Request, response: Response):
    data = await read_customer_body(request, Verify, unique_members=True)
    return await run_in_threadpool(run, request, response, 'challenge', data)


@router.post(PREFIX + '/read')
async def read(request: Request, response: Response):
    data = await read_customer_body(request, View, unique_members=True)
    return await run_in_threadpool(run, request, response, 'session', data)


async def manage(request, response, action, model, *, versioned=True):
    write_headers(request)
    data = await read_customer_body(request, model, unique_members=True)
    version = appointment_if_match(request) if versioned else None
    return await run_in_threadpool(run, request, response, 'session', data, action, version)


@router.post(PREFIX + '/preview')
async def preview(request: Request, response: Response):
    return await manage(request, response, 'preview', View, versioned=False)


@router.post(PREFIX + '/slots')
async def slots(request: Request, response: Response):
    return await manage(request, response, 'slots', Slots)


@router.post(PREFIX + '/cancel')
async def cancel(request: Request, response: Response):
    return await manage(request, response, 'cancel', CustomerCancellationRequest)


@router.post(PREFIX + '/move')
async def move(request: Request, response: Response):
    return await manage(request, response, 'move', CustomerRescheduleRequest)
