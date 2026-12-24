"""Exclusive local storage for the synthetic launcher and its offline copies."""
from contextlib import closing, contextmanager
from functools import lru_cache
from hashlib import file_digest
import os
from pathlib import Path
import re
from secrets import token_hex
import sqlite3
import stat

from app.db import database, guest_claims, owner_setup, staff_invites, staff_moves

DATABASE_NAME = 'synthetic.sqlite3'
MARKER_NAME = '.barbershop-synthetic-v1'
JOURNAL_MAGIC = bytes.fromhex('d9d505f920a163d7')
OWNER_TABLE = """CREATE TABLE synthetic_storage_owner (
    token TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('live','snapshot','inspection')))"""
OWNERS_TABLE = '''CREATE TABLE synthetic_owners (
            email TEXT PRIMARY KEY, business_id INTEGER NOT NULL UNIQUE REFERENCES businesses(id),
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id), slug TEXT NOT NULL UNIQUE,
            card_decision INTEGER CHECK(card_decision IN (0,1)),
            staff_id INTEGER UNIQUE REFERENCES staff(id))'''


def _initialize_database(path, owner_token=None):
    with closing(database.open_development_database(path, create=True)) as db:
        db.execute(OWNERS_TABLE)
        if owner_token is not None:
            db.execute(OWNER_TABLE)
            db.execute("INSERT INTO synthetic_storage_owner VALUES (?, 'live')", (owner_token,))
        db.commit()


def _private_file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError(f'Expected a private, locally owned file: {path.name}')
    return info


@contextmanager
def _locked_directory(directory, *, create=False):
    try:
        import fcntl
    except ImportError:
        raise ValueError('Durable storage requires Unix file locking') from None

    directory = directory.absolute()
    if '..' in directory.parts:
        raise ValueError('Use a physical storage path without ".."')
    for parent in reversed(directory.parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise ValueError('Storage requires stable physical parent directories')
    if create:
        directory.mkdir(mode=0o700)
    descriptor = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Storage must be a private directory owned by the current user')
        if not os.path.samestat(info, directory.lstat()):
            raise ValueError('Storage directory changed while acquiring its lock')
        yield directory
    finally:
        os.close(descriptor)


def _connect(path, mode='ro', *, immutable=False):
    uri = f'{path.as_uri()}?mode={mode}'
    if immutable:
        uri += '&immutable=1'
    db = sqlite3.connect(uri, uri=True, timeout=1)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
    except sqlite3.Error:
        db.close()
        raise
    return db


def _schema(db):
    return {tuple(row) for row in db.execute(
        'SELECT type, name, tbl_name, sql FROM sqlite_schema WHERE sql IS NOT NULL'
    )}


@lru_cache(maxsize=1)
def _expected_schema():
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        db.executescript(database.SCHEMA_PATH.read_text(encoding='utf-8'))
        db.execute(OWNERS_TABLE)
        db.execute(OWNER_TABLE)
        required = _schema(db)
        groups = []
        for ensure in (
            lambda db: db.execute(owner_setup.CREATE),
            lambda db: db.execute(owner_setup.CREATE_GATE),
            staff_invites.ensure, staff_moves.ensure_tables, guest_claims.ensure,
            database.ensure_guest_booking_attempts, database.ensure_owner_booking_attempts,
            database.ensure_customer_cancellations, database.ensure_customer_reschedules,
        ):
            before = _schema(db)
            ensure(db)
            groups.append(_schema(db) - before)
        return required, groups


def _check_identity(db, token, kind):
    if ('table', 'synthetic_storage_owner', 'synthetic_storage_owner', OWNER_TABLE) not in _schema(db):
        raise ValueError('Missing synthetic storage ownership table')
    if db.execute('SELECT token, kind FROM synthetic_storage_owner').fetchmany(2) != [(token, kind)]:
        raise ValueError('Database does not match the synthetic storage marker')


def _verify(db, token, kind):
    _check_identity(db, token, kind)
    required, groups = _expected_schema()
    actual = _schema(db)
    expected = required.union(*(group for group in groups if group & actual))
    if actual != expected:
        raise ValueError('Unexpected synthetic database schema')
    if db.execute('PRAGMA journal_mode').fetchone() != ('delete',):
        raise ValueError('Expected SQLite DELETE journal mode')
    if (db.execute('PRAGMA integrity_check').fetchmany(2) != [('ok',)]
            or db.execute('PRAGMA foreign_key_check').fetchone() is not None):
        raise ValueError('Synthetic database integrity check failed')


def _digest(path):
    with path.open('rb') as file:
        return file_digest(file, 'sha256').hexdigest()


def _publish(staged, final):
    # link is exclusive. Until unlink succeeds the directory and link count
    # both fail verification, including after an interruption.
    os.link(staged, final)
    staged.unlink()


def _seal(path, token, kind):
    info = _private_file(path)
    suffix = '' if kind == 'live' else f' {_digest(path)}'
    marker = path.with_name(MARKER_NAME)
    # Publish the complete marker last. An interrupted copy is never launchable.
    pending = marker.with_suffix('.pending')
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='ascii') as file:
        file.write(f'{info.st_dev}:{info.st_ino} {token} {kind}{suffix}\n')
        file.flush()
        os.fsync(file.fileno())
    _publish(pending, marker)


def _verify_storage(directory, *, kinds, recover=False):
    path = directory / DATABASE_NAME
    marker = directory / MARKER_NAME
    journal = path.with_name(path.name + '-journal')
    names = {item.name for item in directory.iterdir()}
    required = {path.name, marker.name}
    if not required <= names or names - required - {journal.name}:
        raise ValueError('Storage has missing or unexpected files')
    info = _private_file(path)
    with path.open('rb') as file:
        header = file.read(20)
    if not header.startswith(b'SQLite format 3\0') or header[18:20] != b'\1\1':
        raise ValueError('Expected a SQLite database in rollback-journal format')
    if _private_file(marker).st_size > 256:
        raise ValueError('Invalid synthetic storage marker')
    binding = f'{info.st_dev}:{info.st_ino} '
    match = re.fullmatch(
        re.escape(binding) + r'([0-9a-f]{64}) (live|snapshot|inspection)(?: ([0-9a-f]{64}))?\n',
        marker.read_bytes().decode('ascii'),
    )
    if not match:
        raise ValueError('Synthetic storage marker does not match the database file')
    token, kind, digest = match.groups()
    if (kind == 'live') != (digest is None):
        raise ValueError('Invalid checksum field for synthetic storage kind')
    if kind not in kinds:
        raise ValueError(f'Storage kind {kind} is incompatible with this operation')
    if digest is not None and _digest(path) != digest:
        raise ValueError('Synthetic copy checksum failed')
    if journal.name in names:
        if kind != 'live' or not recover:
            raise ValueError('Unexpected rollback journal for this operation')
        size = _private_file(journal).st_size
        with journal.open('rb') as file:
            # SQLite may die before writing the hot-journal magic.
            header = file.read(8)
            if header.rstrip(b'\0') and header != JOURNAL_MAGIC:
                raise ValueError('Unexpected SQLite rollback journal header')
            # The launcher never uses ATTACH or a super-journal filename.
            if size >= 16:
                file.seek(-8, os.SEEK_END)
                if file.read(8) == JOURNAL_MAGIC:
                    raise ValueError('Unexpected SQLite super-journal reference')
        # This read does not process the journal. The immutable ownership table
        # was committed when the storage was first created and is never updated.
        with closing(_connect(path, immutable=True)) as db:
            _check_identity(db, token, kind)
        # SQLite decides whether the journal is hot. A read on a writable
        # connection triggers native rollback when necessary.
        with closing(_connect(path, 'rw')) as db:
            _verify(db, token, kind)
    else:
        with closing(_connect(path)) as db:
            _verify(db, token, kind)
    return path, token, kind


@contextmanager
def _durable_database(directory, *, create):
    with _locked_directory(directory, create=create) as directory:
        if create:
            token = token_hex(32)
            path = directory / DATABASE_NAME
            _initialize_database(path, token)
            _seal(path, token, 'live')
        path, _, kind = _verify_storage(directory, kinds={'live', 'inspection'}, recover=True)
        yield path, kind


def copy_storage(source, destination, *, restore):
    source_kind, target_kind = ('snapshot', 'inspection') if restore else ('live', 'snapshot')
    with _locked_directory(source) as source:
        if destination.absolute().is_relative_to(source):
            raise ValueError('Destination must be outside the source directory')
        path, token, _ = _verify_storage(source, kinds={source_kind})
        with _locked_directory(destination, create=True) as destination:
            copy = destination / DATABASE_NAME
            # A backup initially contains the source identity. Never expose that
            # intermediate database under the launcher's filename.
            staged = destination / (DATABASE_NAME + '.pending')
            os.close(os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            with closing(_connect(path)) as src, closing(_connect(staged, 'rw')) as dst:
                src.backup(dst)
                _verify(dst, token, source_kind)
                # Only the private destination changes. Commit its classification
                # and verify the new identity before publishing a usable marker.
                with dst:
                    dst.execute('UPDATE synthetic_storage_owner SET kind=?', (target_kind,))
                    _verify(dst, token, target_kind)
            _publish(staged, copy)
            _seal(copy, token, target_kind)
            _verify_storage(destination, kinds={target_kind})
