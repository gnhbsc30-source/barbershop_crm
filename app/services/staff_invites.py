"""Limited synthetic membership, never phone-based identity."""
import hashlib
import secrets
import time
from app.db import database, staff_invites as repo
from app.services.authentication import (generate_access_code, parse_access_code, hash_access_secret,
    verify_access_secret, IdentityReference)

DEMO_LIFETIME_SECONDS = 3600  # Simulation only, not a production expiry policy.

class InviteError(ValueError):
    pass

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

class StaffInvites:
    def __init__(self, db, business, clock=time.time):
        self.db, self.business, self.clock = db, business, clock

    def cards(self):
        return repo.cards(self.db, self.business)

    def issue(self, staff, revoke=False, *, destination=None):
        token = secrets.token_urlsafe(32)
        with database.transaction(self.db):
            repo.ensure(self.db)
            if not repo.available_card(self.db, self.business, staff):
                raise InviteError()
            repo.consume_card(self.db, self.business, staff)
            if not revoke:
                repo.insert_invite(self.db, digest(token), self.business, staff, self.clock()+DEMO_LIFETIME_SECONDS, destination)
        return {} if revoke else {'token':token}

    def view(self, token):
        row = repo.view(self.db, digest(token), self.business, self.clock())
        if row is None:
            raise InviteError()
        return row

    def accept(self, token, data, identities):
        code = data.new_code or generate_access_code()
        selector,secret = parse_access_code(code)
        encoded = hash_access_secret(secret)
        with database.transaction(self.db):
            row = self.view(token)
            if data.existing_code:
                old_selector,old_secret = parse_access_code(data.existing_code)
                identity = identities.get(old_selector)
                if not identity or identity.account_kind != 'staff_user' or identity.business_id != self.business:
                    raise InviteError()
                account = repo.staff_account(self.db, self.business, identity.account_id)
                if (not account or not verify_access_secret(account['password_hash'],old_secret)
                    or repo.linked(self.db, identity.account_id)):
                    raise InviteError()
                user = identity.account_id
                code = data.existing_code
            else:
                user = repo.insert_user(self.db, self.business, selector, encoded, data.phone)
            repo.link(self.db, self.business, row['staff_id'], user)
            repo.ensure(self.db)
            repo.insert_account(self.db, self.business, user, data)
            repo.consume(self.db, digest(token))
        return code
