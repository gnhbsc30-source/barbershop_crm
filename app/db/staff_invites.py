"""Additive synthetic-only persistence; caller owns transactions."""
def ensure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS demo_staff_invites (
        digest TEXT PRIMARY KEY, business_id INTEGER NOT NULL, staff_id INTEGER NOT NULL,
        expires REAL NOT NULL, consumed INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY(business_id,staff_id) REFERENCES staff(business_id,id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS demo_staff_accounts (
        business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY(business_id,user_id),
        FOREIGN KEY(business_id,user_id) REFERENCES users(business_id,id))''')

    # Disposable demo migration: unknown prior private details remain NULL.
    columns = {row['name'] for row in db.execute('PRAGMA table_info(demo_staff_accounts)')}
    for column in ('first_name', 'last_name', 'phone', 'email'):
        if column not in columns:
            db.execute(f'ALTER TABLE demo_staff_accounts ADD COLUMN {column} TEXT')


def accounts(db, business, selector=None, account_id=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='demo_staff_accounts'").fetchone():
        return []
    return db.execute('''SELECT u.id,u.username FROM users u JOIN demo_staff_accounts d
        ON (u.business_id,u.id)=(d.business_id,d.user_id)
        WHERE u.business_id=? AND (? IS NULL OR u.username=?) AND (? IS NULL OR u.id=?)''',
        (business,selector,selector,account_id,account_id)).fetchall()


def cards(db, business):
    return [dict(row) for row in db.execute('SELECT id AS staff_id,name AS staff_name FROM staff WHERE business_id=? AND is_active=1 AND user_id IS NULL ORDER BY id', (business,))]

def available_card(db, business, staff):
    return db.execute('SELECT 1 FROM staff WHERE business_id=? AND id=? AND is_active=1 AND user_id IS NULL', (business,staff)).fetchone()

def consume_card(db, business, staff):
    db.execute('UPDATE demo_staff_invites SET consumed=1 WHERE business_id=? AND staff_id=?', (business,staff))

def insert_invite(db, digest, business, staff, expires, destination=None):
    db.execute('INSERT INTO demo_staff_invites(digest,business_id,staff_id,expires) VALUES(?,?,?,?)', (digest,business,staff,expires))
    if destination is not None:
        db.execute('UPDATE demo_staff_invites SET destination=? WHERE digest=?', (destination, digest))

def view(db, digest, business, now):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='demo_staff_invites'").fetchone():
        return None
    return db.execute('''SELECT i.*,s.name AS staff_name,COALESCE(b.display_name,b.business_name) AS salon_name FROM demo_staff_invites i
        JOIN staff s ON (s.business_id,s.id)=(i.business_id,i.staff_id)
        JOIN businesses b ON b.id=i.business_id
        WHERE digest=? AND i.business_id=? AND consumed=0 AND expires>?
        AND s.user_id IS NULL AND s.is_active=1 AND b.is_active=1''', (digest,business,now)).fetchone()

def staff_account(db, business, user):
    return db.execute("SELECT * FROM users WHERE business_id=? AND id=? AND role='STAFF' AND is_active=1", (business,user)).fetchone()

def linked(db, user):
    return db.execute('SELECT 1 FROM staff WHERE user_id=?', (user,)).fetchone()

def insert_user(db, business, selector, encoded, phone):
    return db.execute("INSERT INTO users(business_id,username,password_hash,phone,role) VALUES(?,?,?,?,'STAFF')", (business,selector,encoded,phone)).lastrowid

def link(db, business, staff, user):
    db.execute('UPDATE staff SET user_id=? WHERE business_id=? AND id=?', (user,business,staff))

def insert_account(db, business, user, data):
    db.execute('INSERT INTO demo_staff_accounts(business_id,user_id,first_name,last_name,phone,email) VALUES(?,?,?,?,?,?)', (business,user,data.first_name,data.last_name,data.phone,data.email or None))

def consume(db, digest):
    db.execute('UPDATE demo_staff_invites SET consumed=1 WHERE digest=?', (digest,))

def allowed_owner(db, business, identities):
    return any(ref.account_kind == 'user' and ref.business_id == business and
        db.execute("SELECT 1 FROM users u JOIN businesses b ON b.id=u.business_id WHERE u.id=? AND u.business_id=? AND u.role='OWNER' AND u.is_active=1 AND b.is_active=1", (ref.account_id,business)).fetchone()
        for ref in identities.values())


def initialize_email_pilot(db):
    """Only during creation of a brand new, temporary demo."""
    ensure(db)
    db.execute('ALTER TABLE demo_staff_invites ADD COLUMN destination TEXT')
    db.execute('CREATE UNIQUE INDEX pilot_verified_email ON demo_staff_accounts(email COLLATE NOCASE)')


def membership_filter(db):
    """Static SQL for staff s / users u. Only the disposable pilot decouples booking."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='pilot_verified_email'").fetchone():
        return """EXISTS (SELECT 1 FROM demo_staff_accounts a
            WHERE a.business_id=u.business_id AND a.user_id=u.id AND a.email IS NOT NULL)"""
    return 's.is_active=1'


def email_account(db, email):
    return db.execute('''SELECT u.* FROM demo_staff_accounts a
        JOIN users u ON (u.business_id,u.id)=(a.business_id,a.user_id)
        WHERE a.email=? COLLATE NOCASE''', (email,)).fetchone()


def conflicting_identity(db, email):
    return db.execute('''SELECT 1 FROM synthetic_owners WHERE email=? COLLATE NOCASE
        UNION ALL SELECT 1 FROM customers WHERE email=? COLLATE NOCASE
        UNION ALL SELECT 1 FROM customer_accounts WHERE username=? COLLATE NOCASE
        UNION ALL SELECT 1 FROM users WHERE username=? COLLATE NOCASE LIMIT 1''', (email,)*4).fetchone()


def roster(db, business, now):
    return [dict(row) for row in db.execute('''SELECT s.id AS staff_id,s.name AS staff_name,
        s.is_active AS bookable,u.is_active AS access,
        EXISTS(SELECT 1 FROM demo_staff_invites i WHERE i.staff_id=s.id
            AND i.business_id=s.business_id AND i.consumed=0 AND i.expires>?) AS pending
        FROM staff s LEFT JOIN users u ON (u.business_id,u.id)=(s.business_id,s.user_id)
        WHERE s.business_id=? AND ((s.user_id IS NULL AND s.is_active=1) OR u.role='STAFF')
        ORDER BY s.id''', (now, business))]


def block_access(db, business, staff):
    return db.execute("""UPDATE users SET is_active=0 WHERE business_id=? AND role='STAFF'
        AND id=(SELECT user_id FROM staff WHERE business_id=? AND id=?)""",
        (business, business, staff)).rowcount


def update_profile(db, business, user, data):
    db.execute('UPDATE users SET phone=?,phone_verified=0 WHERE business_id=? AND id=?',
               (data.phone, business, user))
    db.execute('''UPDATE demo_staff_accounts SET first_name=?,last_name=?,phone=?
        WHERE business_id=? AND user_id=?''', (data.first_name, data.last_name, data.phone, business, user))
