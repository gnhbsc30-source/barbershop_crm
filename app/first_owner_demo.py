"""Loopback-only synthetic demo with optional private, reusable storage."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import socket
import sqlite3
from tempfile import TemporaryDirectory


from app.synthetic_storage import DATABASE_NAME, MARKER_NAME, _durable_database, _initialize_database, copy_storage


def create_demo(*, test_port=None, staff_email=False, guest_mobile=None):
    directory = TemporaryDirectory(prefix='barbershop-first-owner-')
    try:
        path = Path(directory.name) / DATABASE_NAME
        _initialize_database(path)
        demo, origin = _application(path, test_port=test_port)
        if staff_email:
            from contextlib import closing
            from app.db import database, staff_invites
            from app.services.staff_email import SyntheticMailbox
            from app.api.staff_invites import pilot_router
            with closing(database.open_development_database(path)) as db, database.transaction(db):
                staff_invites.initialize_email_pilot(db)
            demo.state.staff_email = SyntheticMailbox()
            demo.include_router(pilot_router)
        if guest_mobile is not None:
            from contextlib import closing
            from app.api.guest_view import router
            from app.db.database import open_development_database
            from app.db.guest_view import install
            with closing(open_development_database(path)) as db:
                install(db)
            demo.state.guest_mobile = guest_mobile
            demo.include_router(router)
        return demo, directory, origin
    except BaseException:
        directory.cleanup()
        raise


def _loopback_port():
    while True:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        if port not in (8000, 8010):
            return port


def _application(path, *, test_port=None, inspection=False):
    from app.main import app
    port = test_port if test_port is not None else _loopback_port()
    origin = f'http://127.0.0.1:{port}'
    # Separate application instance; importing this module does not enable the route.
    from fastapi import FastAPI
    from app.api.auth_dependencies import authentication_lifespan
    from app.api.auth import AUTH_EXCEPTION_HANDLERS
    from app.core.local_security import LoopbackSecurityMiddleware
    demo = FastAPI(lifespan=authentication_lifespan, exception_handlers=AUTH_EXCEPTION_HANDLERS,
                   docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    demo.router.routes.extend(app.router.routes)
    from app.api.first_owner import router
    demo.include_router(router)
    demo.state.first_owner_database = path
    demo.state.first_owner_inspection = inspection
    if inspection:
        demo.add_middleware(InspectionMiddleware)
    demo.add_middleware(LoopbackSecurityMiddleware, origin=origin)
    return demo, origin


class InspectionMiddleware:
    """Allow only viewing and the existing session lifecycle on a restored copy."""

    SESSION_ACTIONS = {
        ('POST', '/api/v1/first-owner/code'),
        ('POST', '/api/v1/first-owner/verify'),
        ('POST', '/api/v1/auth/dev-session'),
        ('DELETE', '/api/v1/auth/session'),
    }

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from starlette.responses import JSONResponse

        if (scope['type'] == 'http' and scope['method'] not in ('GET', 'HEAD')
                and (scope['method'], scope['path']) not in self.SESSION_ACTIONS):
            await JSONResponse({'error': {'code': 'RESTORED_COPY_READ_ONLY'}},
                               status_code=403)(scope, receive, send)
            return
        from app.db.database import inspection_mode
        token = inspection_mode.set(True)
        try:
            await self.app(scope, receive, send)
        finally:
            inspection_mode.reset(token)


def main(argv=None):
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    storage = parser.add_mutually_exclusive_group()
    storage.add_argument('--create-storage', type=Path, metavar='DIR',
                         help='create a new private synthetic storage directory')
    storage.add_argument('--storage', type=Path, metavar='DIR',
                         help='reopen a verified synthetic storage directory')
    storage.add_argument('--backup', nargs=2, type=Path, metavar=('STORAGE', 'SNAPSHOT'),
                         help='create a verified snapshot in a new private directory')
    storage.add_argument('--restore', nargs=2, type=Path, metavar=('SNAPSHOT', 'DESTINATION'),
                         help='restore a verified snapshot to a new inspection directory')
    storage.add_argument('--synthetic-guest-view', action='store_true',
                         help='temporary demo only, use the controlling terminal as the simulated mobile')
    args = parser.parse_args(argv)
    if args.backup or args.restore:
        try:
            copy_storage(*(args.backup or args.restore), restore=args.restore is not None)
        except (OSError, ValueError, sqlite3.Error) as error:
            parser.error(f'Synthetic storage refused: {error}. הפתיחה נעצרה. שמרו את הקבצים לבירור.')
        print('Synthetic inspection copy restored' if args.restore else 'Synthetic snapshot verified')
        return
    with ExitStack() as resources:
        if args.create_storage is None and args.storage is None:
            mobile = None
            if args.synthetic_guest_view:
                # No stdout/stderr, web endpoint, provider or persistent OTP log.
                try:
                    terminal = resources.enter_context(open('/dev/tty', 'w', encoding='utf-8'))
                except OSError:
                    parser.error('A private interactive terminal is required for the simulated mobile.')

                def mobile(phone, code):
                    print(f'SIMULATED MOBILE {phone} | OTP {code}', file=terminal, flush=True)

            demo, directory, origin = create_demo(guest_mobile=mobile)
            resources.callback(directory.cleanup)
        else:
            try:
                path, kind = resources.enter_context(_durable_database(
                    args.create_storage or args.storage, create=args.create_storage is not None))
            except (OSError, ValueError, sqlite3.Error) as error:
                parser.error(f'Synthetic storage refused: {error}. הפתיחה נעצרה. שמרו את הקבצים לבירור.')
            demo, origin = _application(path, inspection=kind == "inspection")
        if demo.state.first_owner_inspection:
            print('RESTORED COPY — inspection only. Booking and other data changes are blocked.', flush=True)
        print(f'SYNTHETIC ONLY — no mail. Open {origin}/first-owner', flush=True)
        uvicorn.run(demo, host='127.0.0.1', port=int(origin.rsplit(':',1)[1]),
                    access_log=False, server_header=False, proxy_headers=False)


if __name__ == '__main__':
    main()
