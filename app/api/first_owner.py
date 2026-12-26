"""Synthetic email-code simulation, enabled only by the disposable launcher."""
from contextlib import closing
from secrets import token_urlsafe, randbelow, compare_digest
from time import monotonic

from fastapi import APIRouter, Depends, Request, Response
from starlette.concurrency import run_in_threadpool
from pydantic import Field, ValidationError
from app.core.auth_rate_limit import AuthenticationRateLimitError
from app.api.auth import session_response
from app.api.auth_dependencies import AuthHTTPError, SESSION_COOKIE, require_owner, require_csrf_session
from app.api.booking_dependencies import read_customer_body
from app.api.tenant_context import check_tenant_header
from app.db import database, owner_setup
from app.services.authentication import (generate_access_code, hash_access_secret, credential_fingerprint,
                                          IdentityReference, resolve_principal)
from app.services.owner_setup import Strict

router = APIRouter(prefix='/api/v1/first-owner')


class Email(Strict):
    email: str = Field(pattern=r'^[a-z0-9][a-z0-9._+-]{0,63}@example\.test$')


class Verify(Strict):
    challenge: str = Field(min_length=32, max_length=64)
    code: str = Field(pattern=r'^[0-9]{6}$')


class Card(Strict):
    provides_services: bool
    public_name: str = Field(default='', max_length=120)


def enabled(request: Request):
    if not getattr(request.app.state, 'first_owner_database', None):
        raise AuthHTTPError(404, 'RESOURCE_NOT_FOUND')


def dynamic_identities(db):
    identities = {r['username']: IdentityReference('user', r['business_id'], r['user_id']) for r in db.execute(
        'SELECT o.business_id,o.user_id,u.username FROM synthetic_owners o JOIN users u ON u.id=o.user_id')}
    from app.db import staff_invites
    for row in db.execute('SELECT business_id FROM synthetic_owners'):
        for account in staff_invites.accounts(db, row['business_id']):
            identities[account['username']] = IdentityReference('staff_user', row['business_id'], account['id'])
    return identities


def owner_csrf(context=Depends(require_csrf_session)):
    return require_owner(context)


@router.get('/enabled', dependencies=[Depends(enabled)])
def capability():
    return {'synthetic': True}


@router.post('/code', dependencies=[Depends(enabled)])
async def code(request: Request):
    data = await read_customer_body(request, Email, unique_members=True)
    state = request.app.state
    throttle(state, '_synthetic_email')
    with state.first_owner_lock:
        now = monotonic()
        state.first_owner_codes = {k:v for k,v in state.first_owner_codes.items() if v[2] > now}
        if len(state.first_owner_codes) >= 100:
            raise AuthHTTPError(429, 'TOO_MANY_ATTEMPTS')
        challenge, value = token_urlsafe(32), f'{randbelow(1_000_000):06d}'
        state.first_owner_codes[challenge] = (data.email, value, now + 300)
    return {'challenge':challenge, 'synthetic_code':value}


@router.post('/verify', dependencies=[Depends(enabled)])
async def verify(request: Request, response: Response):
    data = await read_customer_body(request, Verify, unique_members=True)
    return await run_in_threadpool(verify_sync,request,response,data)


def verify_sync(request,response,data):
    state = request.app.state
    throttle(state, '_synthetic_verify')
    with state.first_owner_lock:
        entry = state.first_owner_codes.pop(data.challenge, None)
        if not entry or entry[2] <= monotonic() or not compare_digest(entry[1], data.code):
            raise AuthHTTPError(401, 'INVALID_CREDENTIALS')
    # Retry uses a fresh code for the same email; unique email + serialized transaction
    # returns the previously committed draft even when the original response was lost.
    inspection = state.first_owner_inspection
    boundary = database.read_snapshot if inspection else database.transaction
    with closing(database.open_development_database(state.auth_database_path, read_only=inspection)) as db:
        with boundary(db):
            row = db.execute('SELECT * FROM synthetic_owners WHERE email=?', (entry[0],)).fetchone()
            if getattr(state, 'staff_email', None):
                from app.db.staff_invites import email_account
                if email_account(db, entry[0]):
                    raise AuthHTTPError(401, 'INVALID_CREDENTIALS')
            if row is None:
                if inspection:
                    raise AuthHTTPError(401, 'INVALID_CREDENTIALS')
                business = db.execute("INSERT INTO businesses(business_name) VALUES('מספרה בהקמה')").lastrowid
                access = generate_access_code()
                selector, secret = access.split('.')
                user = db.execute("INSERT INTO users(business_id,username,password_hash,role) VALUES(?,?,?,'OWNER')",
                                  (business, selector, hash_access_secret(secret))).lastrowid
                slug = 'demo-' + token_urlsafe(12).lower().replace('_','a').replace('-','b')
                db.execute('INSERT INTO synthetic_owners(email,business_id,user_id,slug) VALUES(?,?,?,?)',
                           (entry[0],business,user,slug))
                db.execute('INSERT INTO business_settings(business_id) VALUES(?)',(business,))
                owner_setup.save(db,business,1,{'name':'','phone':'','hours':[], 'staff':[], 'services':[], 'blocks':[]},None,first_opening=True)
                row = db.execute('SELECT * FROM synthetic_owners WHERE email=?',(entry[0],)).fetchone()
            identity = IdentityReference('user', row['business_id'], row['user_id'])
            principal = resolve_principal(db, identity)
            fingerprint = credential_fingerprint(db.execute('SELECT password_hash FROM users WHERE id=?',(row['user_id'],)).fetchone()[0])
            setup = owner_setup.read_setup(db,row['business_id'])
            target = '/b/' + row['slug'] + ('/owner/calendar' if inspection and setup['published_snapshot']
                else '/owner/dashboard' if setup['published_snapshot'] else '/owner/setup')
    issued = state.auth_sessions.create(principal,fingerprint,previous_token=request.cookies.get(SESSION_COOKIE))
    response.set_cookie(SESSION_COOKIE,issued.token,max_age=3600,path='/',httponly=True,samesite='strict')
    return {**session_response(issued.context).model_dump(), 'target':target}


@router.post('/card', dependencies=[Depends(enabled)])
async def card(request: Request, context=Depends(owner_csrf)):
    data = await read_customer_body(request,Card,unique_members=True)
    return await run_in_threadpool(card_sync,request,context,data)


def card_sync(request,context,data):
    import json
    from app.services.owner_setup import Configuration
    business = context.principal.business_id
    with closing(database.open_development_database(request.app.state.auth_database_path)) as db:
        with database.transaction(db):
            check_tenant_header(request,db,context.principal)
            if resolve_principal(db, IdentityReference('user',business,context.principal.owner_user_id)) != context.principal:
                raise AuthHTTPError(401,'UNAUTHENTICATED')
            row = db.execute('SELECT * FROM synthetic_owners WHERE business_id=? AND user_id=?',
                             (business,context.principal.owner_user_id)).fetchone()
            if not row:
                raise AuthHTTPError(404,'RESOURCE_NOT_FOUND')
            if row['card_decision'] is not None:
                if bool(row['card_decision']) != data.provides_services:
                    raise AuthHTTPError(409,'CARD_ALREADY_DECIDED')
                return {'staff_id':row['staff_id']}
            setup = owner_setup.read_setup(db,business)
            if setup['published_snapshot']:
                raise AuthHTTPError(409,'CARD_ALREADY_DECIDED')
            config = json.loads(setup['draft'])
            staff = None
            if data.provides_services:
                # Validate deliberate public input using the existing setup rules.
                config['staff'].append({'key':'new-owner','name':data.public_name,'active':True,'hours':config['hours'],'breaks':[]})
                try:
                    Configuration.model_validate(config)
                except ValidationError:
                    raise AuthHTTPError(422,'INVALID_REQUEST') from None
                staff = db.execute('INSERT INTO staff(business_id,user_id,name,is_active) VALUES(?,?,?,0)',
                                   (business,row['user_id'],data.public_name)).lastrowid
                config['staff'][-1]['key'] = str(staff)
                owner_setup.save(db,business,setup['revision']+1,config,None,first_opening=True)
            db.execute('UPDATE synthetic_owners SET card_decision=?,staff_id=? WHERE business_id=?',
                       (data.provides_services,staff,business))
            return {'staff_id':staff}


@router.get('/card', dependencies=[Depends(enabled)])
def card_state(request: Request, context=Depends(require_owner)):
    with closing(database.open_development_database(request.app.state.auth_database_path)) as db:
        check_tenant_header(request,db,context.principal)
        row = db.execute('SELECT card_decision,staff_id FROM synthetic_owners WHERE business_id=? AND user_id=?',
                         (context.principal.business_id,context.principal.owner_user_id)).fetchone()
        if not row:
            raise AuthHTTPError(404,'RESOURCE_NOT_FOUND')
        return dict(row)


def throttle(state, selector):
    try:
        state.auth_limiter.check_and_record(selector)
    except AuthenticationRateLimitError as error:
        raise AuthHTTPError(429,error.code,headers={'Retry-After':str(error.retry_after_seconds)}) from None


class SyntheticSlugs:
    """Read committed locators; never cache a concurrent registration's partial map."""
    def __init__(self, path):
        self.path = path

    def get(self, slug, default=None):
        with closing(database.open_development_database(self.path)) as db:
            row = db.execute('SELECT business_id FROM synthetic_owners WHERE slug=?',(slug,)).fetchone()
            return row['business_id'] if row else default

    def __contains__(self, slug):
        return self.get(slug) is not None
