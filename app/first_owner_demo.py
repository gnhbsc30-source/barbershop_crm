"""Loopback-only synthetic demo with optional private, reusable storage."""
import argparse
from contextlib import ExitStack, closing, contextmanager
import os
from pathlib import Path
from secrets import token_hex
import socket
import sqlite3
import stat
from tempfile import TemporaryDirectory

from app.db import database

DATABASE_NAME = 'synthetic.sqlite3'
MARKER_NAME = '.barbershop-synthetic-v1'


def _initialize_database(path, owner_token=None):
    with closing(database.open_development_database(path, create=True)) as db:
        db.execute('''CREATE TABLE synthetic_owners (
            email TEXT PRIMARY KEY, business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id),
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id), slug TEXT NOT NULL UNIQUE,
            card_decision INTEGER CHECK(card_decision IN (0,1)),
            staff_id INTEGER UNIQUE REFERENCES staff(id))''')
        if owner_token is not None:
            db.execute('CREATE TABLE synthetic_storage_owner (token TEXT NOT NULL)')
            db.execute('INSERT INTO synthetic_storage_owner VALUES (?)', (owner_token,))
        db.commit()


def _private_file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError(f'Expected a private, locally owned file: {path.name}')
    return info


@contextmanager
def _durable_database(directory, *, create):
    try:
        import fcntl
    except ImportError:
        raise ValueError('Durable storage requires Unix file locking') from None

    directory = directory.absolute()
    if '..' in directory.parts or any(parent.is_symlink() for parent in directory.parents):
        raise ValueError('Use a physical storage path without symlinks or ".."')
    if create:
        directory.mkdir(mode=0o700)
    descriptor = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Storage must be a private directory owned by the current user')
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / DATABASE_NAME
        marker = directory / MARKER_NAME
        if create:
            token = token_hex(32)
            _initialize_database(path, token)
            info = _private_file(path)
            marker_fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(marker_fd, 'w', encoding='ascii') as file:
                file.write(f'{info.st_dev}:{info.st_ino} {token}\n')
        else:
            if {item.name for item in directory.iterdir()} != {DATABASE_NAME, MARKER_NAME}:
                raise ValueError('Storage has missing or unexpected files')
            info = _private_file(path)
            if _private_file(marker).st_size > 128:
                raise ValueError('Invalid synthetic storage marker')
            marker_text = marker.read_text(encoding='ascii')
            binding = f'{info.st_dev}:{info.st_ino} '
            token = marker_text.removeprefix(binding).removesuffix('\n')
            if len(token) != 64 or marker_text != f'{binding}{token}\n':
                raise ValueError('Synthetic storage marker does not match the database file')
            with closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)) as db:
                if db.execute('SELECT token FROM synthetic_storage_owner').fetchmany(2) != [(token,)]:
                    raise ValueError('Database does not match the synthetic storage marker')
        yield path
    finally:
        os.close(descriptor)


def create_demo(*, test_port=None):
    directory = TemporaryDirectory(prefix='barbershop-first-owner-')
    try:
        path = Path(directory.name) / DATABASE_NAME
        _initialize_database(path)
        demo, origin = _application(path, test_port=test_port)
        return demo, directory, origin
    except BaseException:
        directory.cleanup()
        raise


def _loopback_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def _application(path, *, test_port=None):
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
    demo.add_middleware(LoopbackSecurityMiddleware, origin=origin)
    return demo, origin


def main(argv=None):
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    storage = parser.add_mutually_exclusive_group()
    storage.add_argument('--create-storage', type=Path, metavar='DIR',
                         help='create a new private synthetic storage directory')
    storage.add_argument('--storage', type=Path, metavar='DIR',
                         help='reopen a verified synthetic storage directory')
    args = parser.parse_args(argv)
    with ExitStack() as resources:
        if args.create_storage is None and args.storage is None:
            demo, directory, origin = create_demo()
            resources.callback(directory.cleanup)
        else:
            try:
                path = resources.enter_context(_durable_database(
                    args.create_storage or args.storage, create=args.create_storage is not None))
            except (OSError, ValueError, sqlite3.Error) as error:
                parser.error(f'Synthetic storage refused: {error}')
            demo, origin = _application(path)
        print(f'SYNTHETIC ONLY — no mail. Open {origin}/first-owner', flush=True)
        uvicorn.run(demo, host='127.0.0.1', port=int(origin.rsplit(':',1)[1]),
                    access_log=False, server_header=False, proxy_headers=False)


if __name__ == '__main__':
    main()
