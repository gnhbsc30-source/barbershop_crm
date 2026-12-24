"""Explicit disposable synthetic demo. Never adopts an existing database or sends mail."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import socket

from app.db import database


def create_demo(*, test_port=None):
    from app.main import app
    directory = TemporaryDirectory(prefix='barbershop-first-owner-')
    path = Path(directory.name) / 'synthetic.sqlite3'
    with closing(database.open_development_database(path, create=True)) as db:
        db.execute('''CREATE TABLE synthetic_owners (
            email TEXT PRIMARY KEY, business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id),
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id), slug TEXT NOT NULL UNIQUE,
            card_decision INTEGER CHECK(card_decision IN (0,1)),
            staff_id INTEGER UNIQUE REFERENCES staff(id))''')
        db.commit()
    port = test_port
    if port is None:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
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
    demo.add_middleware(LoopbackSecurityMiddleware, origin=origin)
    return demo, directory, origin


def main():
    import uvicorn
    demo, directory, origin = create_demo()
    print(f'SYNTHETIC ONLY — no mail. Open {origin}/first-owner', flush=True)
    try:
        uvicorn.run(demo, host='127.0.0.1', port=int(origin.rsplit(':',1)[1]),
                    access_log=False, server_header=False, proxy_headers=False)
    finally:
        directory.cleanup()


if __name__ == '__main__':
    main()
