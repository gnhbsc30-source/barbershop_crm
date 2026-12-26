"""Persistence for the disposable guest viewer. Caller owns the transaction."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from app.core import booking_clock


def install(db):
    db.executescript(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'))


def audit(db, appointment, event):
    db.execute("INSERT INTO guest_view_audit(appointment_id,event) VALUES(?,?)", (appointment, event))


def issue(db, business, appointment, customer, mobile, digest, expires):
    db.execute("""INSERT INTO guest_views
        (business_id,appointment_id,customer_id,mobile_hash,stage,link_hash,link_expires)
        VALUES(?,?,?,?,'active',?,?)""",
        (business, appointment, customer, sha256(mobile.encode()).digest(), digest, expires))
    audit(db, appointment, 'link')


_BINDING = """FROM guest_views v
    JOIN appointments a ON a.business_id=v.business_id AND a.id=v.appointment_id
        AND a.customer_id=v.customer_id AND a.start_datetime=v.link_expires
        AND ((v.stage='active' AND a.status='BOOKED' AND a.cancelled_at IS NULL)
            OR (v.stage='cancelled' AND a.status='CANCELLED' AND a.cancelled_at IS NOT NULL))
    JOIN customers c ON c.business_id=v.business_id AND c.id=v.customer_id
        AND c.customer_type='GUEST' AND c.is_active=1
    JOIN businesses b ON b.id=v.business_id AND b.is_active=1
    JOIN staff s ON s.id=a.staff_id AND s.business_id=v.business_id"""
_PROJECTION = """v.*, b.display_name, b.business_name, b.timezone, s.name AS barber,
    a.start_datetime, c.phone AS mobile"""


def lookup(db, stage, digest):
    if stage == 'link':
        return db.execute(f"SELECT {_PROJECTION} {_BINDING} WHERE v.link_hash=?", (digest,)).fetchone()
    # Table names are fixed, never derived from request input.
    table = {'challenge': 'guest_view_challenges', 'session': 'guest_view_sessions'}.get(stage)
    if table is None:
        return None
    code = ', p.code_hash' if stage == 'challenge' else ''
    return db.execute(f"""SELECT {_PROJECTION}, p.family,p.token_hash,p.csrf_hash,p.expires{code}
        {_BINDING} JOIN {table} p ON p.appointment_id=v.appointment_id
        WHERE p.token_hash=?""", (digest,)).fetchone()


def _family(db, previous):
    if previous is not None:
        prior = db.execute("SELECT family FROM guest_view_generations WHERE token_hash=?", (previous,)).fetchone()
        if prior:
            return prior[0]
    return None


def begin(db, appointment, predecessor, token, csrf, expires, code, retry_at):
    family = _family(db, predecessor) or token
    # Only a pending proof is superseded by a new challenge. An active
    # session remains authorized until successful OTP verification/revocation.
    db.execute("DELETE FROM guest_view_challenges WHERE family=? OR appointment_id=?", (family, appointment))
    db.execute("INSERT INTO guest_view_generations VALUES(?,?)", (token, family))
    db.execute("""INSERT INTO guest_view_challenges(appointment_id,family,token_hash,csrf_hash,code_hash,expires)
                  VALUES(?,?,?,?,?,?)""", (appointment, family, token, csrf, code, expires))
    db.execute("UPDATE guest_views SET retry_at=? WHERE appointment_id=?", (retry_at, appointment))
    audit(db, appointment, 'challenge')


def activate(db, appointment, family, token, csrf, expires, *, predecessor=None):
    # A concurrent cookieless start may have formed a second family. Only
    # successful proof can supersede the session seen with that request.
    prior = _family(db, predecessor) or family
    for row in db.execute("""SELECT appointment_id FROM guest_view_sessions
                            WHERE family IN (?,?) OR appointment_id=?""", (family, prior, appointment)).fetchall():
        audit(db, row[0], 'session_revoked')
    db.execute("DELETE FROM guest_view_sessions WHERE family IN (?,?) OR appointment_id=?", (family, prior, appointment))
    db.execute("DELETE FROM guest_view_challenges WHERE family IN (?,?) OR appointment_id=?", (family, prior, appointment))
    db.execute("INSERT INTO guest_view_generations VALUES(?,?)", (token, family))
    db.execute("INSERT INTO guest_view_sessions VALUES(?,?,?,?,?)", (appointment, family, token, csrf, expires))
    db.execute("UPDATE guest_views SET failures=0 WHERE appointment_id=?", (appointment,))
    audit(db, appointment, 'session')


def reset_challenge(db, appointment, *, failed_token=None, locked_until=None):
    db.execute("""DELETE FROM guest_view_challenges WHERE appointment_id=?
                  AND (? IS NULL OR token_hash=?)""", (appointment, failed_token, failed_token))
    if locked_until is not None:
        db.execute("UPDATE guest_views SET failures=0,retry_at=? WHERE appointment_id=?",
                   (locked_until, appointment))
    if failed_token is not None:
        audit(db, appointment, 'delivery_failed')


def drop_session(db, appointment, token):
    db.execute("DELETE FROM guest_view_sessions WHERE appointment_id=? AND token_hash=?", (appointment, token))


def revoke(db, business, appointment):
    db.execute("""UPDATE guest_views SET stage='revoked',link_hash=NULL
                  WHERE business_id=? AND appointment_id=? AND stage!='revoked'""", (business, appointment))


def failed(db, appointment):
    db.execute("UPDATE guest_views SET failures=failures+1 WHERE appointment_id=?", (appointment,))
    audit(db, appointment, 'failed_code')


def viewed(db, appointment):
    audit(db, appointment, 'view')


def link_remaining(row, now):
    """Validate business civil-time boundary and contact; fail closed on corruption."""
    if not isinstance(row['mobile'], str) or sha256(row['mobile'].encode()).digest() != row['mobile_hash']:
        return None
    if not booking_clock.scheduling_clock_ready(row['timezone']):
        return None
    try:
        expires = datetime.fromisoformat(row['link_expires'])
        if expires.tzinfo is not None:
            return None
        return expires - now
    except (TypeError, ValueError, OverflowError):
        return None


def prepare_schedule_change(db, business, appointment, *, start=None, cancel=False, now):
    """Prepare an optional pilot grant inside the same appointment transaction.

    Never revive a revoked/expired grant. The appointment trigger revokes
    unsynchronized edits. No schema is installed for normal applications.
    """
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='guest_views'").fetchone() is None:
        return
    row = db.execute(f"""SELECT {_PROJECTION} {_BINDING}
        WHERE v.business_id=? AND v.appointment_id=? AND v.stage='active'""", (business, appointment)).fetchone()
    if row is None:
        revoke(db, business, appointment)
        return
    remaining = link_remaining(row, now)
    if remaining is None or remaining.total_seconds() <= 0:
        revoke(db, business, appointment)
        return
    if cancel:
        # A one-time terminal transition needs a new code even if the last
        # active OTP was just issued. Stage/context admission caps still apply.
        db.execute("UPDATE guest_views SET stage='cancelled',retry_at=NULL,failures=0 WHERE appointment_id=?", (appointment,))
        db.execute("DELETE FROM guest_view_challenges WHERE appointment_id=?", (appointment,))
        db.execute("DELETE FROM guest_view_sessions WHERE appointment_id=?", (appointment,))
        audit(db, appointment, 'cancelled')
    else:
        try:
            future = datetime.fromisoformat(start)
            valid = future.tzinfo is None and future > now
        except (TypeError, ValueError, OverflowError):
            valid = False
        if not valid:
            revoke(db, business, appointment)
            return
        if start == row['link_expires']:
            return
        db.execute("UPDATE guest_views SET link_expires=? WHERE appointment_id=?", (start, appointment))
        audit(db, appointment, 'rescheduled')
