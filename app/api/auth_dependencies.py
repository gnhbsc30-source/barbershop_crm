"""HTTP identity composition. Every SQLite lifetime stays in one sync worker."""

from contextlib import asynccontextmanager, closing
from pathlib import Path
import os
from types import MappingProxyType

from fastapi import Depends, Request
from starlette.concurrency import run_in_threadpool

from app.core.auth_rate_limit import AuthenticationRateLimiter
from app.core.auth_sessions import InMemorySessionStore, SessionContext, SessionError
from app.core.config import settings
from app.core.tenant_slugs import local_slug_mapping
from app.core.slot_admission import SlotAdmission
from app.core.local_security import validate_local_startup
from app.core.booking_search_ownership import BookingSearchOwnership
from app.db import database, guest_claims, staff_invites
from app.services.authentication import (
    AuthenticationError, IdentityReference, PrincipalRole, authenticate_access_code_with_fingerprint, parse_access_code,
    resolve_identity_with_fingerprint,
)
from app.services.alternative_selection import InMemoryAlternativeSelectionContextStore
from datetime import datetime, timezone


SESSION_COOKIE = "barbershop_dev_session"


class AuthHTTPError(Exception):
    def __init__(self, status: int, code: str, *, clear_cookie: bool = False, headers=None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.clear_cookie = clear_cookie
        self.headers = headers


def _read_slug_mapping(path):
    with closing(database.open_development_database(path)) as connection:
        return local_slug_mapping(connection)


@asynccontextmanager
async def authentication_lifespan(app):
    demo_path = getattr(app.state, "first_owner_database", None)
    path = Path(demo_path or database.DATABASE_PATH).absolute()
    if demo_path:
        from threading import Lock
        app.state.first_owner_lock = Lock()
        app.state.first_owner_codes = {}
        identities = {}
        from app.api.first_owner import SyntheticSlugs
        app.state.tenant_slugs = SyntheticSlugs(path)
    else:
        identities = await run_in_threadpool(validate_local_startup, path, settings.environment)
        app.state.tenant_slugs = await run_in_threadpool(_read_slug_mapping, path.resolve())
    setup_slug = None if demo_path else os.environ.get("BARBERSHOP_DEV_SETUP_SLUG")
    if setup_slug is not None and setup_slug not in app.state.tenant_slugs:
        raise ValueError("INVALID_DEVELOPMENT_SETUP_SLUG")
    app.state.setup_business_id = app.state.tenant_slugs.get(setup_slug)
    registration_slug = None if demo_path else os.environ.get("BARBERSHOP_DEV_REGISTRATION_SLUG")
    app.state.registration_business_id = app.state.tenant_slugs.get(registration_slug)
    allowed = {ref.business_id for ref in identities.values() if ref.account_kind == "user"}
    if registration_slug is not None and app.state.registration_business_id not in allowed:
        raise ValueError("INVALID_DEVELOPMENT_REGISTRATION_SLUG")
    join_slug = None if demo_path else os.environ.get("BARBERSHOP_SYNTHETIC_STAFF_JOIN_SLUG")
    app.state.staff_join_business_id = None
    if join_slug is not None:
        if settings.environment != "development" or join_slug not in app.state.tenant_slugs:
            raise ValueError("INVALID_SYNTHETIC_STAFF_JOIN")
        business = app.state.tenant_slugs[join_slug]
        from app.dev_data import load_provisioned_identities
        provisioned = await run_in_threadpool(load_provisioned_identities, path.resolve(), environment=settings.environment)
        with closing(database.open_development_database(path)) as connection:
            if not staff_invites.allowed_owner(connection, business, {key: ref for key, ref in identities.items() if provisioned.get(key) == ref}):
                raise ValueError("INVALID_SYNTHETIC_STAFF_JOIN")
        app.state.staff_join_business_id = business
    app.state.auth_database_path = path.resolve()
    app.state.auth_identities = MappingProxyType(identities)
    app.state.slot_admission = SlotAdmission()
    app.state.auth_sessions = InMemorySessionStore()
    app.state.auth_limiter = AuthenticationRateLimiter()
    app.state.booking_contexts = InMemoryAlternativeSelectionContextStore(lambda: datetime.now(timezone.utc))
    app.state.booking_searches = BookingSearchOwnership(app.state.booking_contexts)
    try:
        yield
    finally:
        for attribute in ("staff_join_business_id", "slot_admission", "tenant_slugs", "setup_business_id", "registration_business_id", "auth_database_path", "auth_identities", "auth_sessions", "auth_limiter", "booking_contexts", "booking_searches"):
            delattr(app.state, attribute)


def login_verified_session(app, access_code: str, previous_token: str | None):
    try:
        with closing(database.open_development_database(app.state.auth_database_path)) as connection:
            identities = app.state.auth_identities
            if getattr(app.state, "first_owner_database", None):
                from app.api.first_owner import dynamic_identities
                identities = dynamic_identities(connection)
                if getattr(app.state, "staff_email", None):
                    identities = {k: v for k, v in identities.items() if v.account_kind != "staff_user"}
            business = app.state.registration_business_id
            if business is not None:
                selector, _ = parse_access_code(access_code)
                if selector not in identities:
                    rows = guest_claims.demo_accounts(connection, business, selector=selector)
                    if len(rows) == 1:
                        identities = {selector: IdentityReference("customer_account", business, rows[0]["id"])}
            join_business = app.state.staff_join_business_id
            if join_business is not None:
                selector, _ = parse_access_code(access_code)
                if selector not in identities:
                    rows = staff_invites.accounts(connection, join_business, selector=selector)
                    if len(rows) == 1:
                        identities = {selector: IdentityReference("staff_user", join_business, rows[0]["id"])}
            principal, fingerprint = authenticate_access_code_with_fingerprint(connection, access_code, identities)
    except AuthenticationError:
        # A failed login must not clear or invalidate an existing valid session.
        raise AuthHTTPError(401, "INVALID_CREDENTIALS") from None
    try:
        return app.state.auth_sessions.create(principal, fingerprint, previous_token=previous_token)
    except SessionError as error:
        raise AuthHTTPError(503, error.code) from None


def require_authenticated_session(request: Request) -> SessionContext:
    token = request.cookies.get(SESSION_COOKIE)
    store = request.app.state.auth_sessions
    try:
        context = store.resolve(token)
        matches = [(selector, reference) for selector, reference in request.app.state.auth_identities.items()
                   if reference.business_id == context.principal.business_id
                   and f"{reference.account_kind}:{reference.account_id}" == context.principal.subject]
        with closing(database.open_development_database(request.app.state.auth_database_path)) as connection:
            if getattr(request.app.state, "first_owner_database", None):
                from app.api.first_owner import dynamic_identities
                matches = [(selector, ref) for selector, ref in dynamic_identities(connection).items()
                           if ref.business_id == context.principal.business_id
                           and f"{ref.account_kind}:{ref.account_id}" == context.principal.subject]
            business = request.app.state.registration_business_id
            prefix = "customer_account:"
            if (not matches and business == context.principal.business_id
                    and context.principal.role is PrincipalRole.CUSTOMER
                    and context.principal.subject.startswith(prefix)):
                rows = guest_claims.demo_accounts(connection, business, account_id=int(context.principal.subject[len(prefix):]))
                matches = [(row["username"], IdentityReference("customer_account", business, row["id"])) for row in rows]
            if (not matches and context.principal.role is PrincipalRole.STAFF
                    and context.principal.business_id == request.app.state.staff_join_business_id):
                rows = staff_invites.accounts(connection, context.principal.business_id,
                    account_id=context.principal.staff_user_id)
                matches = [(row["username"], IdentityReference("staff_user", context.principal.business_id, row["id"])) for row in rows]
            if len(matches) != 1:
                raise AuthenticationError()
            selector, reference = matches[0]
            principal, fingerprint = resolve_identity_with_fingerprint(
                connection, reference, expected_selector=selector,
            )
        return store.validate_identity(token, principal, fingerprint)
    except (AuthenticationError, SessionError):
        store.invalidate(token)
        raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True) from None


def require_csrf_session(
    request: Request, context: SessionContext = Depends(require_authenticated_session),
) -> SessionContext:
    try:
        tokens = request.headers.getlist("x-csrf-token")
        request.app.state.auth_sessions.verify_csrf(
            request.cookies.get(SESSION_COOKIE), tokens[0] if len(tokens) == 1 else None,
        )
    except SessionError as error:
        if error.code == "CSRF_FAILED":
            raise AuthHTTPError(403, "CSRF_FAILED") from None
        raise AuthHTTPError(401, "UNAUTHENTICATED", clear_cookie=True) from None
    return context


def require_owner(context: SessionContext = Depends(require_authenticated_session)) -> SessionContext:
    if context.principal.role is not PrincipalRole.OWNER:
        raise AuthHTTPError(403, "FORBIDDEN")
    return context


def require_staff(context: SessionContext = Depends(require_authenticated_session)) -> SessionContext:
    if context.principal.role is not PrincipalRole.STAFF:
        raise AuthHTTPError(403, "FORBIDDEN")
    return context


def require_customer(context: SessionContext = Depends(require_authenticated_session)) -> SessionContext:
    if context.principal.role is not PrincipalRole.CUSTOMER:
        raise AuthHTTPError(403, "FORBIDDEN")
    return context


def ensure_business_access(context: SessionContext, business_id: int) -> None:
    if type(business_id) is not int or business_id != context.principal.business_id:
        raise AuthHTTPError(404, "RESOURCE_NOT_FOUND")
