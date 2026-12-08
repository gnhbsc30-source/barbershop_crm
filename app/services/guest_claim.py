"""Guest invitation and account association for an explicit synthetic tenant."""

from datetime import datetime, timezone
import hashlib
import hmac
import secrets
import sqlite3
import time

from app.db import database, guest_claims, repositories
from app.services.appointment_revision import next_revision, parse_revision
from app.services.authentication import (
    AuthenticationError, credential_fingerprint, hash_access_secret, parse_access_code, verify_access_secret,
)

INVITE_SECONDS = 24 * 3600
CODE_SECONDS = 300
MAX_SENDS = 3
# The demo never stores a plaintext SMS code. Restart invalidates issued codes.
_code_key = secrets.token_bytes(32)


class ClaimError(Exception):
    def __init__(self, code):
        self.code = code


def token_hash(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def issue_invitation(connection, business_id, staff_id, appointment_id, guest_id):
    """Called only on the first successful opt-in guest write, inside its transaction."""
    token = secrets.token_hex(32)
    guest_claims.invite(connection, business_id, staff_id, appointment_id, guest_id,
                        token_hash(token), int(time.time()) + INVITE_SECONDS)
    return token


def code_tag(token, code):
    return hmac.new(_code_key, (token + code).encode("ascii"), "sha256").hexdigest()


class GuestClaim:
    def __init__(self, connection, business, staff, token):
        self.db = connection
        self.scope = (business, staff, token_hash(token))
        self.token = token

    def _current(self, now):
        row = guest_claims.lookup(self.db, *self.scope)
        if not row or row["expires_at"] <= now:
            raise ClaimError("GUEST_INVITATION_UNAVAILABLE")
        return row

    @staticmethod
    def _unclaimed(row):
        if (row["account_id"] is not None or row["status"] != "BOOKED"
                or row["current_customer"] != row["guest_id"] or row["customer_type"] != "GUEST"
                or not row["is_active"]):
            raise ClaimError("GUEST_INVITATION_UNAVAILABLE")

    def start(self, phone):
        with database.transaction(self.db):
            now = int(time.time())
            row = self._current(now)
            self._unclaimed(row)
            if phone != row["phone"]:
                # Consume a request opportunity, even for an incorrect phone.
                if row["sends"] < MAX_SENDS:
                    guest_claims.save_challenge(self.db, self.scope, tag=None, until=now)
            elif row["sends"] < MAX_SENDS:
                code = f"{secrets.randbelow(1_000_000):06d}"
                guest_claims.save_challenge(self.db, self.scope, tag=code_tag(self.token, code),
                                            until=min(now + CODE_SECONDS, row["expires_at"]))
                return code
        raise ClaimError("GUEST_VERIFICATION_UNAVAILABLE")

    def finish(self, code, *, account=None, credentials=None):
        if credentials is not None:
            try:
                selector, secret = parse_access_code(credentials)
            except AuthenticationError:
                raise ClaimError("GUEST_CREDENTIAL_UNAVAILABLE") from None
        tag = code_tag(self.token, code)
        try:
            with database.transaction(self.db):
                now = int(time.time())
                row = self._current(now)
                business = row["business_id"]
                if account is not None:
                    account_id, customer, fingerprint = account
                    fresh = repositories.get_customer_account_identity(self.db, business, account_id)
                    if (not fresh or fresh["customer_id"] != customer or not fresh["is_active"]
                            or not fresh["customer_is_active"] or not fresh["business_is_active"]
                            or credential_fingerprint(fresh["password_hash"]) != fingerprint):
                        raise ClaimError("GUEST_INVITATION_UNAVAILABLE")
                claimed = row["account_id"]
                if claimed is not None:
                    # Recovery is idempotent for the same authenticated account or
                    # the exact signup credential; never authorize from the receipt alone.
                    if account is not None and claimed == account[0] and row["claimed_customer_id"] == account[1]:
                        return
                    if credentials and row["created_account"]:
                        saved = repositories.get_customer_account_identity(self.db, business, claimed)
                        if (saved and saved["is_active"] and saved["username"] == selector
                                and saved["customer_id"] == row["claimed_customer_id"]
                                and verify_access_secret(saved["password_hash"], secret)):
                            return claimed
                    raise ClaimError("GUEST_INVITATION_UNAVAILABLE")
                self._unclaimed(row)
                if (not row["code_tag"] or row["code_until"] <= now or not row["remaining"]):
                    raise ClaimError("GUEST_CODE_EXPIRED")
                if not hmac.compare_digest(row["code_tag"], tag):
                    guest_claims.failed_challenge(self.db, self.scope)
                else:
                    if credentials is not None:
                        customer = repositories.create_customer(
                            self.db, business, name=row["name"], phone=row["phone"], customer_type="REGISTERED")
                        account_id = guest_claims.create_demo_account(
                            self.db, business, customer, selector, hash_access_secret(secret))
                    revision = next_revision(parse_revision(row["updated_at"]), datetime.now(timezone.utc).replace(tzinfo=None))
                    if not guest_claims.attach_appointment(
                        self.db, row, account_id, customer, revision, credentials is not None
                    ):
                        raise ClaimError("GUEST_INVITATION_UNAVAILABLE")
                    return account_id
        except sqlite3.IntegrityError:
            raise ClaimError("GUEST_CREDENTIAL_UNAVAILABLE") from None
        except AuthenticationError:
            raise ClaimError("GUEST_INVITATION_UNAVAILABLE") from None
        # Raise only after the write transaction has committed the failed try.
        raise ClaimError("GUEST_CODE_INVALID")
