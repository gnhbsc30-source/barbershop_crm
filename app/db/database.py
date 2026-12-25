import sqlite3
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from app.core.config import settings


# Only the restored launcher sets this for the duration of an ASGI request.
# The request context follows FastAPI's worker threads, including imported helpers.
inspection_mode = ContextVar("inspection_mode", default=False)

BASE_DIR = Path(__file__).resolve().parents[2]
DATABASE_PATH = BASE_DIR / settings.database_path
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
GUEST_BOOKING_ATTEMPTS_SQL = SCHEMA_PATH.with_name("guest_booking_attempts.sql").read_text(encoding="utf-8")
OWNER_BOOKING_ATTEMPTS_SQL = SCHEMA_PATH.with_name("owner_booking_attempts.sql").read_text(encoding="utf-8")

CUSTOMER_CANCELLATIONS_SQL = SCHEMA_PATH.with_name("customer_cancellations.sql").read_text(encoding="utf-8")


CUSTOMER_RESCHEDULES_SQL = SCHEMA_PATH.with_name("customer_reschedules.sql").read_text(encoding="utf-8")


def get_connection() -> sqlite3.Connection:
    """Create and configure a SQLite database connection."""
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


def initialize_database() -> None:
    """Create the database schema only when the database is new."""
    with get_connection() as connection:
        table_exists = connection.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'businesses'
            """
        ).fetchone()

        if table_exists is None:
            schema = SCHEMA_PATH.read_text(encoding="utf-8")
            connection.executescript(schema)


def close_connection(connection: sqlite3.Connection) -> None:
    """Close a SQLite database connection."""
    connection.close()


def open_development_database(path: Path, *, create: bool = False, read_only: bool = False) -> sqlite3.Connection:
    """Explicit dev-tool connection; never adopt/create a DB by accident.

    The caller validates the dedicated private development path. Existing normal
    application connection and initialization behavior stays unchanged.
    """
    read_only = read_only or inspection_mode.get()
    if create and read_only:
        raise ValueError("Cannot create a database in read-only mode")
    if create:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
    mode = "ro" if read_only else "rw"
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        if create:
            connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def read_snapshot(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Keep related SELECTs consistent; never commit writes from a read workflow."""
    connection.execute("BEGIN")
    try:
        yield connection
    finally:
        connection.rollback()


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Provide one short write transaction for an application service.

    Database-specific locking stays here, so callers only depend on the
    transaction boundary rather than on SQLite commands.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except Exception:
        connection.rollback()
        raise
    else:
        connection.commit()


def ensure_owner_booking_attempts(connection: sqlite3.Connection) -> None:
    """Add the receipt table within the caller's authenticated write transaction."""
    connection.execute(OWNER_BOOKING_ATTEMPTS_SQL)


def ensure_customer_cancellations(connection: sqlite3.Connection) -> None:
    """Adopt the optional event table inside the cancellation transaction."""
    connection.execute(CUSTOMER_CANCELLATIONS_SQL)
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_cancellations_recent "
        "ON customer_cancellations (business_id, cancelled_at DESC, appointment_id DESC)"
    )


def ensure_customer_reschedules(connection: sqlite3.Connection) -> None:
    """Adopt the optional outbox within the authenticated write transaction."""
    connection.execute(CUSTOMER_RESCHEDULES_SQL)


def ensure_guest_booking_attempts(connection: sqlite3.Connection) -> None:
    """Adopt the receipt table only within the guest write transaction."""
    connection.execute(GUEST_BOOKING_ATTEMPTS_SQL)
