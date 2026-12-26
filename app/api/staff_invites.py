"""Explicit opt-in local synthetic join endpoints."""
from contextlib import closing
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.api.auth_dependencies import (AuthHTTPError, SESSION_COOKIE, require_owner, require_authenticated_session, require_csrf_session, login_verified_session)
from app.api.booking_dependencies import read_customer_body, query_keys
from app.api.tenant_context import check_tenant_header
from app.db import database
from app.services.staff_invites import StaffInvites, InviteError, digest
from app.services.authentication import AuthenticationError
from app.services.staff_email import EmailInvites
from app.api.first_owner import Email, Verify
from app.core.auth_sessions import SessionError
from app.api.auth import session_response
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix='/api/v1')

pilot_router = APIRouter(prefix='/api/v1')


class Destination(Email):
    @field_validator('email')
    @classmethod
    def valid_address(cls, value):
        if '..' in value or '.@' in value:
            raise ValueError('Invalid address')
        return value


class Login(Destination, Verify):
    pass


class Token(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    token: str = Field(min_length=43,max_length=43,repr=False)

class Profile(Token):
    first_name: str = Field(min_length=1,max_length=80,pattern=r'\S')
    last_name: str = Field(min_length=1,max_length=80,pattern=r'\S')
    phone: str = Field(min_length=5,max_length=24,pattern=r'^[+0-9 -]+$')

class Join(Profile, Verify):
    @field_validator('phone')
    @classmethod
    def phone_digits(cls, value):
        digits = value.removeprefix('+').replace('-', '').replace(' ', '')
        if not digits.isdigit() or not 5 <= len(digits) <= 15:
            raise ValueError('Invalid phone')
        return value


class Accept(Profile):
    email: str = Field(default='',max_length=120)
    mock_verified: bool
    new_code: str | None = Field(default=None,min_length=60,max_length=60,repr=False)
    existing_code: str | None = Field(default=None,min_length=60,max_length=60,repr=False)


def active(request, *, business_id=None, slug=None):
    query_keys(request)
    business = getattr(request.app.state,'staff_join_business_id',None)
    if getattr(request.app.state, 'first_owner_database', None):
        with closing(database.open_development_database(request.app.state.auth_database_path)) as db:
            row = db.execute('SELECT business_id FROM synthetic_owners WHERE business_id=? OR slug=?',
                             (business_id, slug)).fetchone()
            business = row['business_id'] if row else None
    if business is None:
        raise AuthHTTPError(404,'RESOURCE_NOT_FOUND')
    return business


def owner(request, context, action):
    fresh = require_owner(require_authenticated_session(request))
    if fresh != context:
        raise AuthHTTPError(401,'UNAUTHENTICATED')
    business = active(request, business_id=context.principal.business_id)
    if context.principal.business_id != business:
        raise AuthHTTPError(404,'RESOURCE_NOT_FOUND')
    with closing(database.open_development_database(request.app.state.auth_database_path)) as db:
        check_tenant_header(request,db,context.principal)
        try:
            mailbox = getattr(request.app.state, 'staff_email', None)
            return action(EmailInvites(db, business, mailbox) if mailbox else StaffInvites(db, business))
        except InviteError:
            raise AuthHTTPError(409,'INVITE_UNAVAILABLE') from None


def csrf_owner(context=Depends(require_csrf_session)):
    return require_owner(context)

@router.get('/owner/staff-invites')
def cards(request: Request, context=Depends(require_owner)):
    return owner(request, context, lambda service: {'staff': service.cards(),
        **({'staff_email': True} if isinstance(service, EmailInvites) else {})})

@router.post('/owner/staff-invites/{staff_id}')
async def issue(staff_id: int, request: Request, context=Depends(csrf_owner)):
    destination = None
    if getattr(request.app.state, 'staff_email', None):
        destination = (await read_customer_body(request, Destination, unique_members=True)).email
    return await run_in_threadpool(owner, request, context,
                                   lambda service: service.issue(staff_id, destination=destination))


@pilot_router.post('/owner/staff-invites/{staff_id}/block')
def block(staff_id: int, request: Request, context=Depends(csrf_owner)):
    return owner(request, context, lambda service: service.block(staff_id))


@router.post('/owner/staff-invites/{staff_id}/revoke')
def revoke(staff_id: int, request: Request, context=Depends(csrf_owner)):
    return owner(request,context,lambda service: service.issue(staff_id,True))


def public(request, slug, data, action='preview'):
    business = active(request, slug=slug)
    if request.app.state.tenant_slugs.get(slug) != business:
        raise AuthHTTPError(404,'RESOURCE_NOT_FOUND')
    if SESSION_COOKIE in request.cookies:
        raise AuthHTTPError(409,'SIGN_OUT_FIRST')
    if request.headers.getlist('x-csrf-protection') != ['1']:
        raise AuthHTTPError(403,'CSRF_FAILED')
    mailbox = getattr(request.app.state, 'staff_email', None)
    selector = '_synthetic_staff_join'
    if mailbox:
        subject = data.token if isinstance(data, Token) else data.email
        selector = digest(action + ':' + subject)
    from app.core.auth_rate_limit import AuthenticationRateLimitError
    try:
        request.app.state.auth_limiter.check_and_record(selector)
    except AuthenticationRateLimitError as error:
        raise AuthHTTPError(429,error.code,headers={'Retry-After':str(error.retry_after_seconds)}) from None
    try:
        with closing(database.open_development_database(request.app.state.auth_database_path)) as db:
            service = EmailInvites(db, business, mailbox) if mailbox else StaffInvites(db, business)
            if action == 'send_join':
                return service.send_join(data.token)
            if action == 'send_login':
                return service.send_login(data.email)
            if action == 'login':
                return service.login(data)
            if action == 'accept':
                if mailbox:
                    return service.join(data)
                if not data.mock_verified:
                    raise InviteError()
                return service.accept(data.token,data,request.app.state.auth_identities)
            row = service.view(data.token)
            return {'salon_name':row['salon_name'],'staff_name':row['staff_name']}
    except (InviteError,AuthenticationError):
        raise AuthHTTPError(409,'INVITE_UNAVAILABLE') from None

@router.post('/public/businesses/{slug}/staff-invite')
async def preview(slug: str, request: Request):
    data = await read_customer_body(request,Token,unique_members=True)
    return await run_in_threadpool(public,request,slug,data)

@router.post('/public/businesses/{slug}/staff-invite/accept')
async def accept(slug: str, request: Request):
    if getattr(request.app.state, 'staff_email', None):
        return await email_action(request, slug, Join, 'accept')
    data = await read_customer_body(request,Accept,unique_members=True)
    # Membership commits before the established login path can create a session.
    code = await run_in_threadpool(public,request,slug,data,'accept')
    issued = await run_in_threadpool(login_verified_session,request.app,code,None)
    from starlette.responses import JSONResponse
    response = JSONResponse({'session':session_response(issued.context).model_dump(mode='json'),'access_code':code})
    response.set_cookie(SESSION_COOKIE,issued.token,max_age=3600,path='/',httponly=True,samesite='strict',secure=False)
    return response


async def email_action(request, slug, model, action):
    data = await read_customer_body(request, model, unique_members=True)
    result = await run_in_threadpool(public, request, slug, data, action)
    if action in ('send_join', 'send_login'):
        return result
    try:
        issued = request.app.state.auth_sessions.create(*result)
    except SessionError as error:
        raise AuthHTTPError(503, error.code) from None
    from starlette.responses import JSONResponse
    response = JSONResponse(session_response(issued.context).model_dump(mode='json'))
    response.set_cookie(SESSION_COOKIE, issued.token, max_age=3600, path='/', httponly=True, samesite='strict')
    return response


@pilot_router.post('/public/businesses/{slug}/staff-invite/code')
async def join_code(slug: str, request: Request):
    return await email_action(request, slug, Token, 'send_join')


@pilot_router.post('/public/businesses/{slug}/staff-login/code')
async def login_code(slug: str, request: Request):
    return await email_action(request, slug, Destination, 'send_login')


@pilot_router.post('/public/businesses/{slug}/staff-login/verify')
async def login(slug: str, request: Request):
    return await email_action(request, slug, Login, 'login')
