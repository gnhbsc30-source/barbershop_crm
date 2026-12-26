"""Single-use synthetic authorization, never a customer identity."""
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
LINK_SECONDS, CODE_SECONDS, SESSION_SECONDS = 900, 180, 300


def digest(value):
    return sha256(value.encode()).digest()


def issue(db, business, appointment, customer, mobile):
    link = token_hex(32)
    store.issue(db, business, appointment, customer, mobile, digest(link), monotonic() + LINK_SECONDS)
    return '/guest-view#' + link


def operate(db, stage, token, *, csrf='', code='', previous=None, deliver=None):
    # Commit failed attempts as well. A denied operation never returns a projection.
    with transaction(db):
        row = store.lookup(db, stage, digest(token))
        now = monotonic()
        if not row or row['mobile'] != MOBILE:
            return None
        business, appointment = row['business_id'], row['appointment_id']
        expiry = row['link_expires'] if stage == 'link' else row['expires']
        if now >= expiry:
            if stage == 'challenge' and now < row['link_expires']:
                store.reset_challenge(db, appointment)
                return None
            store.revoke(db, business, appointment)
            return None
        if stage != 'link' and not compare_digest(row['csrf_hash'], digest(csrf)):
            return None
        if stage == 'session':
            milliseconds = min(5000, int((expiry - now) * 1000))
            if milliseconds <= 0:
                return None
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
                        digest(proof), min(expiry, now + CODE_SECONDS), digest(fresh + otp),
                        now + RESEND_SECONDS)
        elif stage == 'challenge':
            if not compare_digest(row['code_hash'], digest(token + code)):
                store.failed(db, appointment)
                if row['failures'] >= 4:
                    # Lock this proof, not the unconsumed link. Restarts before
                    # the fifth failure never reset the accumulated count.
                    store.reset_challenge(db, appointment, locked_until=now + RESEND_SECONDS)
                    return None
                return RETRY_CODE
            store.activate(db, appointment, digest(fresh), digest(proof), now + SESSION_SECONDS)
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
