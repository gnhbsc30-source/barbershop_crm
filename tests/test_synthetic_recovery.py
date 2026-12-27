"""Crash and snapshot regression tests using only generated local storage."""
from contextlib import closing, contextmanager
from datetime import date, timedelta
import json
import os
import signal
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from app.db import database
from app.api import guest_booking as guest_admission
from app.first_owner_demo import _application
from app.services import guest_booking
from app.synthetic_storage import DATABASE_NAME, MARKER_NAME, _durable_database, copy_storage
from test_customer_booking_api import confirmation


@contextmanager
def demo(storage, *, create=False):
    # Every call models a separate launcher process/lifetime. TestClient
    # does not restart the Python module, so isolate its volatile process
    # budget here while retaining the real limiter, limits and clock.
    with patch.object(guest_admission, '_budget', {}), _durable_database(storage, create=create) as (path, kind):
        app, origin = _application(path, test_port=18776, inspection=kind == 'inspection')
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
            yield client, {'Origin': origin, 'X-CSRF-Protection': '1'}


def sign_in(client, headers, email='recovery@example.test'):
    code = client.post('/api/v1/first-owner/code', headers=headers, json={'email': email})
    assert code.status_code == 200
    challenge = code.json()
    return client.post('/api/v1/first-owner/verify', headers=headers, json={
        'challenge': challenge['challenge'], 'code': challenge['synthetic_code'],
    })


def open_salon(client, headers, email):
    owner = sign_in(client, headers, email).json()
    slug = owner['target'].split('/')[2]
    owner_headers = {**headers, 'X-CSRF-Token': owner['csrf_token']}
    assert client.post('/api/v1/first-owner/card', headers=owner_headers,
                       json={'provides_services': False}).status_code == 200
    draft = client.get('/api/v1/owner/setup').json()
    hours = [{'day': i, 'start': '09:00', 'end': '18:00'} for i in range(7)]
    configuration = {
        **draft['configuration'], 'name': 'Synthetic recovery', 'phone': '0505550100',
        'hours': hours,
        'staff': [{'key': 'new-staff', 'name': 'Demo staff', 'active': True,
                   'hours': hours, 'breaks': []}],
        'services': [{'key': 'new-cut', 'name': 'Demo haircut', 'duration': 30,
                      'cents': 8000, 'active': True, 'staff': ['new-staff']}],
    }
    result = client.patch('/api/v1/owner/setup', headers=owner_headers, json={
        'revision': draft['revision'], 'configuration': configuration,
    })
    assert result.status_code == 200, result.text
    opened = client.post('/api/v1/owner/setup/publish', headers=owner_headers,
                         json={'revision': result.json()['revision'], 'confirm': True})
    assert opened.status_code == 200, opened.text
    assert opened.json()['open'] is False
    opened = client.post('/api/v1/owner/setup/publish', headers=owner_headers,
                         json={'revision': opened.json()['revision'], 'action': 'open', 'confirm': True})
    assert opened.status_code == 200, opened.text
    service = int(opened.json()['configuration']['services'][0]['key'])
    staff = int(opened.json()['configuration']['staff'][0]['key'])
    assert opened.json()['open'] is True
    return slug, owner_headers, staff, service


@pytest.fixture
def scenario(tmp_path):
    storage = tmp_path.resolve() / 'live'
    day = (date.today() + timedelta(days=7)).isoformat()
    with demo(storage, create=True) as (client, headers):
        slug, owner_headers, staff, service = open_salon(client, headers, 'recovery@example.test')
        invite = client.post(f'/api/v1/owner/staff-invites/{staff}', headers=owner_headers)
        assert invite.status_code == 200, invite.text
        assert client.delete('/api/v1/auth/session', headers=owner_headers).status_code == 204
        staff_session = client.post(f'/api/v1/public/businesses/{slug}/staff-invite/accept',
                                    headers=headers, json={
            'token': invite.json()['token'], 'first_name': 'Demo', 'last_name': 'Staff',
            'phone': '0505550105', 'mock_verified': True,
        })
        assert staff_session.status_code == 200, staff_session.text
        client.cookies.clear()
        root = f'/api/v1/public/businesses/{slug}/barbers/{staff}/guest'
        slots = client.get(root + f'/slots?date={day}&service_id={service}').json()
        payloads = [
            {'attempt_key': key * 64, 'name': f'Demo guest {key}', 'phone': '0505550101',
             'start_datetime': slot['start_datetime'], 'service_ids': [service],
             'confirmation': confirmation(slots)}
            for key, slot in zip('ab', slots['slots'][::4], strict=False)
        ]
        assert len(payloads) == 2
        assert client.post(root + '/booking', headers=headers, json=payloads[0]).status_code == 201
    return storage, root, payloads[1], day, staff_session.json()['access_code']


def counts(storage):
    with closing(database.open_development_database(storage / DATABASE_NAME)) as db:
        return tuple(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in (
            'appointments', 'customers', 'appointment_items', 'guest_booking_attempts',
        ))


def test_booking_budget_is_process_wide_and_resets_on_launcher_restart(scenario):
    storage, root, payload, day, _ = scenario
    with demo(storage) as (client, headers):
        # Twelve real admissions, including idempotent retries; no threshold
        # patch or synthetic clock. The thirteenth must be refused even when
        # targeting a different salon in the same process.
        for _ in range(12):
            receipt = client.post(root + '/booking', headers=headers, json=payload)
            assert receipt.status_code == 201, receipt.text
        assert counts(storage) == (2, 2, 2, 2)
        slug, _, staff, service = open_salon(client, headers, 'second@example.test')
        client.cookies.clear()
        other_root = f'/api/v1/public/businesses/{slug}/barbers/{staff}/guest'
        slots = client.get(other_root + f'/slots?date={day}&service_id={service}').json()
        other_payload = {
            'attempt_key': 'c' * 64, 'name': 'Demo guest c', 'phone': '0505550101',
            'start_datetime': slots['slots'][0]['start_datetime'], 'service_ids': [service],
            'confirmation': confirmation(slots),
        }
        limited = client.post(other_root + '/booking', headers=headers, json=other_payload)
        assert limited.status_code == 429
        assert limited.json() == {'error': {'code': 'GUEST_BOOKING_BUSY'}}
        assert int(limited.headers['Retry-After']) > 0
        assert counts(storage) == (2, 2, 2, 2)
    with demo(storage) as (client, headers):
        receipt = client.post(other_root + '/booking', headers=headers, json=other_payload)
        assert receipt.status_code == 201, receipt.text
        assert counts(storage) == (3, 3, 3, 3)


@pytest.mark.parametrize('committed', [False, True])
def test_process_death_at_booking_transaction_boundary(scenario, committed):
    storage, root, payload, _, _ = scenario
    worker = '''
from contextlib import contextmanager
import json, os, signal, sys
from app.db import database
from app.services import guest_booking
from test_synthetic_recovery import demo
from pathlib import Path

@contextmanager
def interrupt(db):
    db.execute('PRAGMA cache_size=2')
    db.execute('PRAGMA cache_spill=ON')
    with database.transaction(db):
        yield db
        assert db.execute('SELECT count(*) FROM appointments').fetchone()[0] == 2
        if sys.argv[3] == 'False':
            # Force dirty pages to disk before commit, without changing the schema.
            db.executemany('INSERT INTO businesses(business_name) VALUES (?)', [('x'*4000,)]*24)
            os.kill(os.getpid(), signal.SIGKILL)
    os.kill(os.getpid(), signal.SIGKILL)

with demo(Path(sys.argv[1])) as (client, headers):
    guest_booking.transaction = interrupt
    client.post(sys.argv[2] + '/booking', headers=headers, json=json.load(sys.stdin))
raise AssertionError('booking never reached crash boundary')
'''
    child = subprocess.run([sys.executable, '-c', worker, str(storage), root, str(committed)],
                           input=json.dumps(payload), text=True, capture_output=True, timeout=15,
                           env={**os.environ, 'PYTHONPATH': 'tests:.'})
    assert child.returncode == -signal.SIGKILL, child.stderr
    journal = storage / (DATABASE_NAME + '-journal')
    if not committed:
        assert journal.read_bytes()[:8] == bytes.fromhex('d9d505f920a163d7')
        marker = storage / MARKER_NAME
        valid = marker.read_bytes()
        marker.write_bytes(b' '.join(valid.split()[:2]) + b'\n')
        before = contents(storage)
        with pytest.raises(ValueError):
            with _durable_database(storage, create=False):
                pytest.fail('ambiguous database reached recovery')
        assert contents(storage) == before
        marker.write_bytes(valid)
    with demo(storage) as (client, headers):
        assert not journal.exists()
        assert counts(storage) == ((2,) if committed else (1,)) * 4
        for _ in range(2):
            receipt = client.post(root + '/booking', headers=headers, json=payload)
            assert receipt.status_code == 201, receipt.text
            assert receipt.json()['start_datetime'] == payload['start_datetime']
        assert counts(storage) == (2, 2, 2, 2)


def test_booking_exception_rolls_back(scenario, monkeypatch):
    storage, root, payload, _, _ = scenario

    @contextmanager
    def fail_before_commit(db):
        with database.transaction(db):
            yield db
            raise RuntimeError('synthetic transaction failure')

    with demo(storage) as (client, headers):
        with monkeypatch.context() as patch:
            patch.setattr(guest_booking, 'transaction', fail_before_commit)
            response = client.post(root + '/booking', headers=headers, json=payload)
            assert response.status_code == 503
        assert counts(storage) == (1, 1, 1, 1)
        assert client.post(root + '/booking', headers=headers, json=payload).status_code == 201


def command(*arguments):
    return subprocess.run([sys.executable, '-m', 'app.first_owner_demo', *map(str, arguments)],
                          capture_output=True, text=True, timeout=10)


def test_verified_restore_preserves_snapshot_and_blocks_writes(scenario):
    storage, root, payload, day, code = scenario
    snapshot = storage.parent / 'snapshot'
    restored = storage.parent / 'restored'
    with demo(storage):
        assert command('--backup', storage, snapshot).returncode == 2
    assert command('--backup', storage, storage / 'nested-snapshot').returncode == 2
    assert not (storage / 'nested-snapshot').exists()
    result = command('--backup', storage, snapshot)
    assert result.returncode == 0, result.stderr
    assert command('--storage', snapshot).returncode == 2
    assert command('--restore', snapshot, snapshot / 'nested-restore').returncode == 2
    assert not (snapshot / 'nested-restore').exists()
    with demo(storage) as (client, headers):
        assert client.post(root + '/booking', headers=headers, json=payload).status_code == 201
    assert command('--restore', snapshot, storage).returncode == 2
    result = command('--restore', snapshot, restored)
    assert result.returncode == 0, result.stderr
    assert command('--restore', snapshot, restored).returncode == 2
    before = (restored / DATABASE_NAME).read_bytes()
    end = date.fromisoformat(day) + timedelta(days=1)
    calendar_query = {'from_date': day, 'to_date_exclusive': end.isoformat()}
    with demo(restored) as (client, headers):
        assert client.get('/api/v1/owner/appointments').status_code == 401
        assert client.get('/api/v1/staff/appointments').status_code == 401
        assert sign_in(client, headers, 'unknown@example.test').status_code == 401
        owner = sign_in(client, headers)
        assert owner.status_code == 200
        owner_headers = {**headers, 'X-CSRF-Token': owner.json()['csrf_token']}
        owner_calendar = client.get('/api/v1/owner/appointments', params=calendar_query)
        assert owner_calendar.status_code == 200, owner_calendar.text
        assert 'Demo guest a' in owner_calendar.text and 'Demo guest b' not in owner_calendar.text
        for endpoint in ('/api/v1/owner/appointments', '/api/v1/customer/appointments',
                         '/api/v1/customer/booking-searches/1/selection', root + '/booking'):
            refused = client.post(endpoint, headers=owner_headers, json=payload)
            assert refused.json() == {'error': {'code': 'RESTORED_COPY_READ_ONLY'}}
        assert client.delete('/api/v1/auth/session', headers=owner_headers).status_code == 204
        staff = client.post('/api/v1/auth/dev-session', headers=headers, json={'access_code': code})
        assert staff.status_code == 200, staff.text
        staff_calendar = client.get('/api/v1/staff/appointments', params=calendar_query)
        assert staff_calendar.status_code == 200, staff_calendar.text
        assert 'Demo guest a' in staff_calendar.text and 'Demo guest b' not in staff_calendar.text
        refused = client.patch('/api/v1/staff/appointments/1/move', headers=headers, json={})
        assert refused.json() == {'error': {'code': 'RESTORED_COPY_READ_ONLY'}}
    assert counts(restored) == (1, 1, 1, 1)
    assert counts(storage) == (2, 2, 2, 2)
    assert (restored / DATABASE_NAME).read_bytes() == before


@pytest.mark.parametrize('unexpected', ['symlink', 'hardlink', 'junk-journal', 'schema', 'wal'])
def test_refuses_unsafe_storage(tmp_path, unexpected):
    storage = tmp_path.resolve() / 'live'
    target = storage / DATABASE_NAME
    with _durable_database(storage, create=True):
        pass
    journal = target.with_name(target.name + '-journal')
    if unexpected == 'symlink':
        journal.symlink_to(target)
    elif unexpected == 'hardlink':
        os.link(target, journal)
    elif unexpected in ('junk-journal', 'wal'):
        file = journal if unexpected == 'junk-journal' else target.with_name(target.name + '-wal')
        file.touch(mode=0o600)
        file.write_bytes(b'unexpected content')
    else:
        with closing(sqlite3.connect(target)) as db:
            db.execute('CREATE TABLE unexpected (x)')
    assert command('--storage', storage).returncode == 2
    if unexpected != 'schema':
        assert journal.is_symlink() or journal.exists() or unexpected == 'wal'


@pytest.mark.parametrize('journal_size', [0, 512], ids=['empty', 'zero-header'])
def test_private_nonhot_journal_preserves_booking_and_requires_resolved_backup(scenario, journal_size):
    """A legitimate pre-header crash residue is not an unrelated file.

    Live recovery leaves the original identity and booking intact. Offline copy
    remains stricter until a subsequent real booking transaction clears the
    journal. Explicit file modes keep this contract independent of umask.
    """
    from hashlib import sha256
    from stat import S_IMODE

    storage, root, payload, _, _ = scenario
    path = storage / DATABASE_NAME
    marker = storage / MARKER_NAME
    journal = storage / (DATABASE_NAME + '-journal')
    destination = storage.parent / 'snapshot'
    tables = ('appointments', 'customers', 'appointment_items', 'guest_booking_attempts')

    def state(db_path):
        with closing(database.open_development_database(db_path, read_only=True)) as db:
            assert [tuple(row) for row in db.execute('PRAGMA integrity_check')] == [('ok',)]
            assert db.execute('PRAGMA foreign_key_check').fetchone() is None
            schema = set(tuple(row) for row in db.execute(
                'SELECT type, name, tbl_name, sql FROM sqlite_schema WHERE sql IS NOT NULL'
            ))
            owner = [tuple(row) for row in db.execute('SELECT token, kind FROM synthetic_storage_owner')]
            rows = {table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                    for table in tables}
            return schema, owner, rows

    assert not journal.exists()
    original_marker = marker.read_bytes()
    original_stat = path.stat()
    original_schema, original_owner, original_rows = state(path)
    assert counts(storage) == (1, 1, 1, 1)
    assert all(len(rows) == 1 for rows in original_rows.values())
    binding, token, kind = original_marker.decode('ascii').split()
    assert binding == f'{original_stat.st_dev}:{original_stat.st_ino}'
    assert kind == 'live' and original_owner == [(token, 'live')]

    journal.write_bytes(bytes(journal_size))
    journal.chmod(0o600)
    assert S_IMODE(journal.stat().st_mode) == 0o600
    unresolved = contents(storage)
    with pytest.raises(ValueError, match='Unexpected rollback journal for this operation'):
        copy_storage(storage, destination, restore=False)
    assert not destination.exists()
    assert contents(storage) == unresolved

    # No fixture cleanup/reseal or direct journal deletion: let the normal
    # durable launcher verify the exact live DB as a SQLite recovery input.
    with _durable_database(storage, create=False) as (recovered_path, recovered_kind):
        assert recovered_path == path and recovered_kind == 'live'
        assert os.path.samestat(original_stat, path.stat())
        assert state(path) == (original_schema, original_owner, original_rows)
        assert marker.read_bytes() == original_marker
    # SQLite's read of this nonhot residue must not silently turn an
    # unresolved journal into a backup-ready source.
    assert journal.read_bytes() == bytes(journal_size)
    assert contents(storage) == unresolved
    with pytest.raises(ValueError, match='Unexpected rollback journal for this operation'):
        copy_storage(storage, destination, restore=False)
    assert not destination.exists()
    assert contents(storage) == unresolved

    # Prove clearing through a legitimate application transaction, not by
    # deleting a journal or tweaking SQLite/schema in the test.
    with demo(storage) as (client, headers):
        receipt = client.post(root + '/booking', headers=headers, json=payload)
        assert receipt.status_code == 201, receipt.text
        assert receipt.json()['start_datetime'] == payload['start_datetime']
    assert not journal.exists()
    assert marker.read_bytes() == original_marker
    assert os.path.samestat(original_stat, path.stat())
    assert counts(storage) == (2, 2, 2, 2)
    final_schema, final_owner, final_rows = state(path)
    assert final_schema == original_schema and final_owner == original_owner
    for table, rows in final_rows.items():
        assert len(rows) == 2
        original, = original_rows[table]
        assert rows.count(original) == 1, table

    # A valid offline backup can now be performed; independently verify
    # its binding, classification, digest and complete transaction rows.
    before_copy = contents(storage)
    copy_storage(storage, destination, restore=False)
    assert contents(storage) == before_copy
    assert {item.name for item in destination.iterdir()} == {DATABASE_NAME, MARKER_NAME}
    copy = destination / DATABASE_NAME
    copied_stat = copy.stat()
    copied_binding, copied_token, copied_kind, digest = (destination / MARKER_NAME).read_text().split()
    assert copied_binding == f'{copied_stat.st_dev}:{copied_stat.st_ino}'
    assert copied_token == token and copied_kind == 'snapshot'
    assert sha256(copy.read_bytes()).hexdigest() == digest
    assert state(copy) == (final_schema, [(token, 'snapshot')], final_rows)


def test_refuses_raw_copies_and_modified_snapshot(tmp_path):
    from shutil import copy2
    source = tmp_path.resolve() / 'source'
    raw = tmp_path.resolve() / 'raw'
    snapshot = tmp_path.resolve() / 'snapshot'
    target = tmp_path.resolve() / 'target'
    with _durable_database(source, create=True):
        pass
    raw.mkdir(mode=0o700)
    for name in (DATABASE_NAME, MARKER_NAME):
        copy2(source / name, raw / name)
    assert 'marker does not match' in command('--storage', raw).stderr
    result = command('--backup', source, snapshot)
    assert result.returncode == 0, result.stderr
    with closing(sqlite3.connect(snapshot / DATABASE_NAME)) as db:
        db.execute("INSERT INTO businesses(business_name) VALUES('Modified synthetic snapshot')")
        db.commit()
    assert 'checksum failed' in command('--restore', snapshot, target).stderr
    assert not target.exists()


def contents(directory):
    return {item.name: item.read_bytes() for item in directory.iterdir()}


@pytest.mark.parametrize('damage', [
    'prefix', 'truncated', 'false-live', 'false-live-journal', 'false-inspection',
    'legacy', 'legacy-new-marker', 'live-digest', 'missing-digest', 'missing-marker', 'bad-digest',
])
def test_ambiguous_storage_is_preserved(tmp_path, damage):
    from hashlib import sha256

    live = tmp_path.resolve() / 'live'
    with _durable_database(live, create=True):
        pass
    storage = live
    if damage in ('truncated', 'false-live', 'false-live-journal', 'missing-digest', 'bad-digest'):
        snapshot = live.parent / 'snapshot'
        storage = live.parent / 'inspection'
        copy_storage(live, snapshot, restore=False)
        copy_storage(snapshot, storage, restore=True)
    marker = storage / MARKER_NAME
    path = storage / DATABASE_NAME
    binding, token, *_ = marker.read_text().split()
    if damage.startswith('legacy'):
        with closing(sqlite3.connect(path)) as db:
            db.execute('DROP TABLE synthetic_storage_owner')
            db.execute('CREATE TABLE synthetic_storage_owner (token TEXT NOT NULL)')
            db.execute('INSERT INTO synthetic_storage_owner VALUES (?)', (token,))
            db.commit()
    if damage == 'missing-marker':
        marker.unlink()
    elif damage == 'prefix':
        marker.write_text(marker.read_text().split(' ', 1)[1])
    elif damage in ('truncated', 'legacy'):
        marker.write_text(f'{binding} {token}\n')
    elif damage == 'bad-digest':
        marker.write_text(f'{binding} {token} inspection {"0" * 64}\n')
    elif damage == 'missing-digest':
        marker.write_text(f'{binding} {token} inspection\n')
    elif damage in ('false-inspection', 'live-digest'):
        kind = 'inspection' if damage == 'false-inspection' else 'live'
        marker.write_text(f'{binding} {token} {kind} {sha256(path.read_bytes()).hexdigest()}\n')
    else:
        marker.write_text(f'{binding} {token} live\n')
    if damage == 'false-live-journal':
        journal = storage / (DATABASE_NAME + '-journal')
        journal.touch(mode=0o600)
        journal.write_bytes(bytes(512))
    before = contents(storage)
    for _ in range(2):
        with pytest.raises(ValueError):
            with _durable_database(storage, create=False):
                pytest.fail('ambiguous storage opened')
        assert contents(storage) == before


def test_inspection_closes_setup_links_and_stale_booking(scenario):
    live, root, payload, day, _ = scenario
    snapshot, restored = live.parent / 'snapshot', live.parent / 'inspection'
    source = contents(live)
    copy_storage(live, snapshot, restore=False)
    backup = contents(snapshot)
    copy_storage(snapshot, restored, restore=True)
    before = contents(restored)
    for _ in range(2):
        with demo(restored) as (client, headers):
            for endpoint in ('/services', f"/slots?date={day}&service_id={payload['service_ids'][0]}"):
                result = client.get(root + endpoint)
                assert result.status_code == 409
                assert result.json() == {'error': {'code': 'CUSTOMER_BOOKING_NOT_OPEN'}}
            assert client.get(root.split('/barbers/')[0]).json()['inspection'] is True
            assert client.post(root + '/booking', headers=headers, json=payload).status_code == 403
            owner = sign_in(client, headers).json()
            auth = {**headers, 'X-CSRF-Token': owner['csrf_token']}
            setup = client.get('/api/v1/owner/setup').json()
            assert setup['open'] is False
            assert client.get('/api/v1/owner/booking-links').json() == {'staff': []}
            reopen = client.post('/api/v1/owner/setup/publish', headers=auth, json={
                'revision': setup['revision'], 'action': 'open', 'confirm': True})
            assert reopen.status_code == 403
            assert reopen.json() == {'error': {'code': 'RESTORED_COPY_READ_ONLY'}}
            assert client.patch('/api/v1/owner/setup', headers=auth, json={
                'revision': setup['revision'], 'configuration': setup['configuration']}).status_code == 403
        assert contents(restored) == before
    assert contents(snapshot) == backup
    assert contents(live) == source


def test_invite_between_active_salons_is_scoped_and_single_use(tmp_path):
    storage = tmp_path.resolve() / 'live'
    with demo(storage, create=True) as (client, headers):
        first, auth, staff, _ = open_salon(client, headers, 'first@example.test')
        token = client.post(f'/api/v1/owner/staff-invites/{staff}', headers=auth).json()['token']
        client.cookies.clear()
        other, _, _, _ = open_salon(client, headers, 'second@example.test')
        assert first != other
        client.cookies.clear()
        data = dict(token=token, first_name='Demo', last_name='Staff', phone='0505550105', mock_verified=True)
        foreign = f'/api/v1/public/businesses/{other}/staff-invite'
        local = f'/api/v1/public/businesses/{first}/staff-invite'
        before = contents(storage)
        for url, body in [(foreign, {'token': token}), (foreign + '/accept', data)]:
            refused = client.post(url, headers=headers, json=body)
            assert refused.status_code == 409
            assert refused.json() == {'error': {'code': 'INVITE_UNAVAILABLE'}}
            assert 'set-cookie' not in refused.headers
            assert client.get('/api/v1/auth/me').status_code == 401
            assert contents(storage) == before
        assert client.post(local, headers=headers, json={'token': token}).status_code == 200
        accepted = client.post(local + '/accept', headers=headers, json=data)
        assert accepted.status_code == 200
        assert client.get('/api/v1/auth/tenant-context/' + first).status_code == 200
        client.cookies.clear()
        assert client.post(local + '/accept', headers=headers, json=data).status_code == 409


@pytest.mark.parametrize('restore', [False, True])
def test_copy_interrupted_before_publication_preserves_source(tmp_path, monkeypatch, restore):
    source = tmp_path.resolve() / 'live'
    with _durable_database(source, create=True):
        pass
    if restore:
        backup = source.parent / 'backup'
        copy_storage(source, backup, restore=False)
        source = backup
    before = contents(source)
    target = source.parent / 'target'

    def fail_sync(fd):
        raise OSError('interrupted publication')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'fsync', fail_sync)
        with pytest.raises(OSError, match='interrupted publication'):
            copy_storage(source, target, restore=restore)
    assert contents(source) == before
    assert not (target / MARKER_NAME).exists()
    with pytest.raises(ValueError):
        with _durable_database(target, create=False):
            pytest.fail('unpublished destination opened')


def test_legacy_snapshot_with_valid_external_checksum_is_not_restorable(tmp_path):
    from hashlib import sha256
    snapshot = tmp_path.resolve() / 'old'
    with _durable_database(snapshot, create=True) as (path, _):
        binding, token, _ = (snapshot / MARKER_NAME).read_text().split()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DROP TABLE synthetic_storage_owner')
            db.execute('CREATE TABLE synthetic_storage_owner (token TEXT NOT NULL)')
            db.execute('INSERT INTO synthetic_storage_owner VALUES (?)', (token,))
        digest = sha256(path.read_bytes()).hexdigest()
        (snapshot / MARKER_NAME).write_text(f'{binding} {token} snapshot {digest}\n')
    before = contents(snapshot)
    destination = snapshot.parent / 'target'
    with pytest.raises(ValueError):
        copy_storage(snapshot, destination, restore=True)
    assert contents(snapshot) == before
    assert not destination.exists()


def test_inspection_read_handler_cannot_write_even_by_mistake(tmp_path):
    live = tmp_path.resolve() / 'live'
    with _durable_database(live, create=True):
        pass
    snapshot, restored = live.parent / 'snapshot', live.parent / 'inspection'
    copy_storage(live, snapshot, restore=False)
    copy_storage(snapshot, restored, restore=True)
    before = contents(restored)
    with _durable_database(restored, create=False) as (path, kind):
        app, origin = _application(path, test_port=18776, inspection=kind == 'inspection')

        @app.get('/api/v1/test-read')
        def accidental_write():
            with closing(database.open_development_database(path)) as db:
                with pytest.raises(sqlite3.OperationalError) as error:
                    db.execute("INSERT INTO businesses(business_name) VALUES ('Demo')")
                assert error.value.sqlite_errorcode == sqlite3.SQLITE_READONLY
            return {'blocked': True}

        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
            assert client.get('/api/v1/test-read').json() == {'blocked': True}
    assert contents(restored) == before
