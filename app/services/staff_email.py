"""Disposable first-owner pilot. Only the test process can read simulated mail."""
import secrets
from threading import Lock
from time import monotonic

from app.db import database, staff_invites as repo, staff_moves
from app.services.authentication import AuthenticationError, IdentityReference, hash_access_secret, resolve_identity_with_fingerprint
from app.services.staff_invites import StaffInvites, InviteError, digest


class SyntheticMailbox:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self._lock = Lock()
        self._pending = {}

    def send(self, key, email):
        with self._lock:
            now = self.clock()
            self._pending = {k: v for k, v in self._pending.items() if v[3] > now}
            if len(self._pending) >= 100 and key not in self._pending:
                raise InviteError()
            challenge = secrets.token_urlsafe(32)
            code = f'{secrets.randbelow(1_000_000):06d}'
            while key in self._pending and code == self._pending[key][2]:
                code = f'{secrets.randbelow(1_000_000):06d}'
            self._pending[key] = (email, challenge, code, now + 300)
            return {'challenge': challenge}

    def receive(self, recipient, challenge):
        """Out of band only. Never registered as a route."""
        with self._lock:
            return next((code for email, ref, code, until in self._pending.values()
                         if email == recipient and ref == challenge and until > self.clock()), None)

    def verify(self, key, email, data):
        with self._lock:
            item = self._pending.get(key)
            if (not item or item[0] != email or item[1] != data.challenge
                    or item[3] <= self.clock() or not secrets.compare_digest(item[2], data.code)):
                raise InviteError()
            del self._pending[key]


class EmailInvites(StaffInvites):
    def __init__(self, db, business, mailbox):
        super().__init__(db, business, mailbox.clock)
        self.mailbox = mailbox

    def cards(self):
        return repo.roster(self.db, self.business, self.clock())

    def block(self, staff):
        with database.transaction(self.db):
            if not repo.block_access(self.db, self.business, staff):
                raise InviteError()
        return {}

    def _account(self, email):
        account = repo.email_account(self.db, email)
        if repo.conflicting_identity(self.db, email) or (account and (
                account['business_id'] != self.business or account['role'] != 'STAFF' or not account['is_active'])):
            raise InviteError()
        return account

    def send_join(self, token):
        with database.transaction(self.db):
            row = self.view(token)
            return self.mailbox.send(('join', digest(token)), row['destination'])

    def send_login(self, email):
        # An unknown address gets an indistinguishable receipt, never membership.
        try:
            account = self._account(email)
            if account:
                self._identity(account)
                return self.mailbox.send(('login', self.business, email), email)
        except (InviteError, AuthenticationError):
            pass
        return {'challenge': secrets.token_urlsafe(32)}

    def _identity(self, account):
        return resolve_identity_with_fingerprint(self.db,
            IdentityReference('staff_user', self.business, account['id']), expected_selector=account['username'])

    def login(self, data):
        with database.read_snapshot(self.db):
            self.mailbox.verify(('login', self.business, data.email), data.email, data)
            account = self._account(data.email)
            if not account:
                raise InviteError()
            return self._identity(account)

    def join(self, data):
        with database.transaction(self.db):
            row = self.view(data.token)
            email = row['destination']
            self.mailbox.verify(('join', digest(data.token)), email, data)
            account = self._account(email)
            if account:
                user = account['id']
                if repo.linked(self.db, user):
                    raise InviteError()
                repo.update_profile(self.db, self.business, user, data)
            else:
                # The shared session verifier requires an Argon2 fingerprint.
                # No usable password or access code is issued or retained.
                user = repo.insert_user(self.db, self.business, secrets.token_urlsafe(12),
                                        hash_access_secret(secrets.token_urlsafe(32)), data.phone)
                repo.insert_account(self.db, self.business, user, data.model_copy(update={'email': email}))
            repo.link(self.db, self.business, row['staff_id'], user)
            if staff_moves.grant_generation(self.db, self.business, row['staff_id'], user) is not None:
                staff_moves.set_grant(self.db, self.business, row['staff_id'], user, False)
            repo.consume(self.db, digest(data.token))
            return self._identity(repo.staff_account(self.db, self.business, user))
