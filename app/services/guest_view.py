"""Appointment-scoped synthetic authorization, never a customer identity."""
from datetime import datetime
from hashlib import sha256
from secrets import compare_digest, randbelow, token_hex
from time import monotonic

from app.core.tenant_slugs import public_display_name
from app.db import guest_view as store, repositories
from app.db.database import transaction
from app.services.booking_confirmation import format_cents, real_to_cents

# The temporary launcher provisions exactly one simulated handset.
RETRY_CODE = object()
THROTTLED = object()
RESEND_SECONDS = 60
MOBILE = '0500000000'
CODE_SECONDS, SESSION_SECONDS = 180, 300


class GuestManagementDenied(Exception):
    def __init__(self, invalidated=None):
        self.invalidated = invalidated
        super().__init__('Guest management denied')


def business_now():
    # All scheduling services use the validated business-local civil clock.
    # Link validity is checked against that clock; OTP/session TTLs remain
    # monotonic and cannot be extended by moving an appointment.
    return datetime.now()


def digest(value):
    return sha256(value.encode()).digest()


def issue(db, business, appointment, customer, mobile):
    row = db.execute("""SELECT start_datetime FROM appointments WHERE business_id=?
                       AND id=? AND customer_id=? AND status='BOOKED'""",
                     (business, appointment, customer)).fetchone()
    if not row:
        raise RuntimeError('Synthetic appointment missing')
    link = token_hex(32)
    store.issue(db, business, appointment, customer, mobile, digest(link), row[0])
    return '/guest-view#' + link


def operate(db, stage, token, *, csrf='', code='', previous=None, previous_session=None, deliver=None, management=None):
    # Commit failed attempts as well. A denied operation never returns a projection.
    with transaction(db):
        row = store.lookup(db, stage, digest(token))
        now = monotonic()
        if not row or row['mobile'] != MOBILE:
            return None
        business, appointment = row['business_id'], row['appointment_id']
        # Link authority is tied to civil-time appointment start and is
        # independent of the short monotonic OTP/session lifetimes.
        remaining = store.link_remaining(row, business_now())
        if remaining is None or remaining.total_seconds() <= 0:
            store.revoke(db, business, appointment)
            return None
        if stage != 'link':
            if not compare_digest(row['csrf_hash'], digest(csrf)):
                return None
            expiry = row['expires']
            if now >= expiry:
                if stage == 'challenge':
                    store.reset_challenge(db, appointment)
                else:
                    store.drop_session(db, appointment, digest(token))
                return None
        if stage == 'session':
            milliseconds = min(5000, int((expiry - now) * 1000), int(remaining.total_seconds() * 1000))
            if milliseconds <= 0:
                return None
            if management is not None:
                if row['stage'] != 'active':
                    return None
                # Recheck the *same* appointment grant inside the mutation's
                # write transaction, after potentially expensive availability.
                def current_authority():
                    current = store.lookup(db, 'session', digest(token))
                    if not current or current['appointment_id'] != appointment or current['stage'] != 'active':
                        raise GuestManagementDenied()
                    left = store.link_remaining(current, business_now())
                    elapsed = current['expires'] - monotonic()
                    if left is None or left.total_seconds() <= 0:
                        raise GuestManagementDenied('link')
                    if elapsed <= 0:
                        raise GuestManagementDenied('session')
                    milliseconds = min(5000, int(elapsed * 1000), int(left.total_seconds() * 1000))
                    if milliseconds <= 0:
                        raise GuestManagementDenied()
                    return milliseconds
                # Domain writes must roll back on denial, but an observed
                # expired link must stay revoked under the same write lock.
                db.execute("SAVEPOINT guest_management")
                try:
                    result = management(db, row, current_authority)
                except GuestManagementDenied as error:
                    db.execute("ROLLBACK TO guest_management")
                    db.execute("RELEASE guest_management")
                    if error.invalidated == 'link':
                        store.revoke(db, business, appointment)
                    elif error.invalidated == 'session':
                        store.drop_session(db, appointment, digest(token))
                    return None
                else:
                    db.execute("RELEASE guest_management")
                    return result
            if row['stage'] == 'cancelled':
                # Terminal receipt intentionally has no other appointment fields
                # or action authority. The pre-cancellation time is frozen.
                store.viewed(db, appointment)
                return milliseconds, {'status': 'CANCELLED', 'start_datetime': row['link_expires']}
            items = repositories.get_customer_appointment_items(db, business, row['customer_id'], [appointment])
            if not items:
                return None
            store.viewed(db, appointment)
            return milliseconds, {
                'business': public_display_name(row), 'barber': row['barber'], 'start_datetime': row['start_datetime'],
                'services': [item['service_name'] for item in items],
                'total_duration_minutes': sum(item['duration_minutes'] for item in items),
                'total_price': format_cents(sum(real_to_cents(item['price']) for item in items)),
            }

        fresh, proof = token_hex(32), token_hex(32)
        if stage == 'link':
            if row['retry_at'] is not None and now < row['retry_at']:
                return THROTTLED
            otp = f'{randbelow(1_000_000):06d}'
            store.begin(db, appointment, digest(previous) if previous else None, digest(fresh),
                        digest(proof), now + CODE_SECONDS, digest(fresh + otp), now + RESEND_SECONDS)
        elif stage == 'challenge':
            if not compare_digest(row['code_hash'], digest(token + code)):
                store.failed(db, appointment)
                if row['failures'] >= 4:
                    # Lock this proof, not the durable link or another proved session.
                    # Restarts before the fifth failure never reset the count.
                    store.reset_challenge(db, appointment, locked_until=now + RESEND_SECONDS)
                    return None
                return RETRY_CODE
            store.activate(db, appointment, row['family'], digest(fresh), digest(proof), now + SESSION_SECONDS,
                           predecessor=digest(previous_session) if previous_session else None)
        else:
            return None
    if stage == 'link':
        try:
            deliver(row['mobile'], otp)
        except Exception:
            with transaction(db):
                store.reset_challenge(db, appointment, failed_token=digest(fresh))
            raise RuntimeError('Synthetic delivery failed') from None
    return fresh, proof
