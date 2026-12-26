"""Persistence for the disposable guest viewer. Caller owns the transaction."""
from pathlib import Path


def install(db):
    db.executescript(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'))


def issue(db, business, appointment, customer, mobile, digest, expires):
    db.execute("""INSERT INTO guest_views
        (business_id,appointment_id,customer_id,mobile,stage,link_hash,link_expires,expires)
        VALUES(?,?,?,?,'link',?,?,?)""", (business, appointment, customer, mobile, digest, expires, expires))


def lookup(db, stage, digest):
    return db.execute("""SELECT v.*, b.display_name, b.business_name, s.name AS barber, a.start_datetime
        FROM guest_views v
        JOIN appointments a ON a.business_id=v.business_id AND a.id=v.appointment_id
            AND a.customer_id=v.customer_id AND a.status='BOOKED'
        JOIN customers c ON c.business_id=v.business_id AND c.id=v.customer_id
            AND c.phone=v.mobile AND c.customer_type='GUEST' AND c.is_active=1
        JOIN businesses b ON b.id=v.business_id AND b.is_active=1
        JOIN staff s ON s.id=a.staff_id AND s.business_id=v.business_id
        WHERE (?='link' AND v.link_hash=? AND v.stage IN ('link','challenge'))
           OR (v.stage=? AND v.token_hash=?)""", (stage, digest, stage, digest)).fetchone()


def begin(db, appointment, previous, token, csrf, expires, code, retry_at):
    prior = db.execute("SELECT family FROM guest_view_generations WHERE token_hash=?", (previous,)).fetchone()
    family = prior[0] if prior else token
    # A second request may carry the same predecessor as an earlier, delayed response.
    for row in db.execute("""SELECT business_id, appointment_id, stage FROM guest_views
                            WHERE family=? AND appointment_id!=? AND stage IN ('challenge','session')""",
                          (family, appointment)).fetchall():
        if row['stage'] == 'session':
            revoke(db, row['business_id'], row['appointment_id'])
        else:
            reset_challenge(db, row['appointment_id'])
    db.execute("INSERT INTO guest_view_generations VALUES(?,?)", (token, family))
    db.execute("""UPDATE guest_views SET stage='challenge', family=?, token_hash=?, csrf_hash=?,
                  expires=?, code_hash=?, retry_at=? WHERE appointment_id=?""",
               (family, token, csrf, expires, code, retry_at, appointment))


def activate(db, appointment, token, csrf, expires):
    db.execute("""INSERT INTO guest_view_generations SELECT ?,family FROM guest_views
                  WHERE appointment_id=?""", (token, appointment))
    db.execute("""UPDATE guest_views SET stage='session', link_hash=NULL, token_hash=?, csrf_hash=?,
                  expires=?, code_hash=NULL WHERE appointment_id=?""", (token, csrf, expires, appointment))


def reset_challenge(db, appointment, *, failed_token=None, locked_until=None):
    db.execute("""UPDATE guest_views SET stage='link', token_hash=NULL, csrf_hash=NULL,
                  code_hash=NULL, expires=link_expires, retry_at=COALESCE(?,retry_at),
                  failures=CASE WHEN ? IS NULL THEN failures ELSE 0 END
                  WHERE appointment_id=? AND stage='challenge'
                  AND (? IS NULL OR token_hash=?)""", (locked_until, locked_until, appointment, failed_token, failed_token))
    if failed_token is not None:
        db.execute("INSERT INTO guest_view_audit VALUES(?, 'delivery_failed', CURRENT_TIMESTAMP)", (appointment,))


def revoke(db, business, appointment):
    db.execute("""UPDATE guest_views SET stage='revoked', link_hash=NULL, token_hash=NULL, csrf_hash=NULL, code_hash=NULL
                  WHERE business_id=? AND appointment_id=?""", (business, appointment))


def failed(db, appointment):
    db.execute("UPDATE guest_views SET failures=failures+1 WHERE appointment_id=?", (appointment,))


def viewed(db, appointment):
    db.execute("INSERT INTO guest_view_audit(appointment_id,event) VALUES(?,'view')", (appointment,))
