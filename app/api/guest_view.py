"""Mounted exclusively by the opt-in temporary launcher."""
from contextlib import closing
import re

from fastapi import APIRouter, Request, Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from app.api.auth_dependencies import AuthHTTPError
from app.api.booking_dependencies import read_customer_body
from app.api.customer_booking_models import StrictModel
from app.api.guest_booking import AttemptKey, admit, write_headers
from app.api.web import WEB_BUILD
from app.db.database import open_development_database
from app.services.guest_view import RETRY_CODE, THROTTLED, RESEND_SECONDS, digest, operate

router = APIRouter()
PREFIX = '/api/v1/guest-view'
COOKIE = 'synthetic_guest_view'


class Start(StrictModel):
    link: AttemptKey


class Verify(StrictModel):
    code: str = Field(pattern=r'^[0-9]{6}$', min_length=6, max_length=6)


class View(StrictModel):
    pass


@router.get('/guest-view')
def shell():
    return FileResponse(WEB_BUILD / 'index.html', media_type='text/html')


def run(request, response, stage, data):
    state = request.app.state
    csrf = ''
    tokens = [part.partition('=')[2] for line in request.headers.getlist('cookie')
              for part in line.split(';') if part.partition('=')[0].strip() == COOKIE]
    if len(tokens) > 1 or (tokens and not re.fullmatch('[0-9a-f]{64}', tokens[0])):
        raise AuthHTTPError(403, 'GUEST_VIEW_DENIED')
    previous = tokens[0] if tokens else None
    if stage == 'link':
        token = data.link
    else:
        proofs = request.headers.getlist('x-csrf-token')
        if not previous or len(proofs) != 1 or not re.fullmatch('[0-9a-f]{64}', proofs[0]):
            raise AuthHTTPError(403, 'GUEST_VIEW_DENIED')
        token, csrf = previous, proofs[0]
    admit('view-' + stage, scope=digest(token))
    with closing(open_development_database(state.auth_database_path)) as db:
        result = operate(db, stage, token, csrf=csrf, code=getattr(data, 'code', ''),
                         previous=previous, deliver=state.guest_mobile)
    if result is THROTTLED:
        raise AuthHTTPError(429, 'GUEST_VIEW_BUSY', headers={'Retry-After': str(RESEND_SECONDS)})
    if result is RETRY_CODE:
        raise AuthHTTPError(403, 'GUEST_CODE_RETRY')
    if not result:
        raise AuthHTTPError(403, 'GUEST_VIEW_DENIED')
    if stage == 'session':
        milliseconds, visit = result
        response.headers['X-View-TTL-Ms'] = str(milliseconds)
        return visit
    cookie, proof = result
    response.set_cookie(COOKIE, cookie, path=PREFIX, httponly=True, samesite='strict',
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
