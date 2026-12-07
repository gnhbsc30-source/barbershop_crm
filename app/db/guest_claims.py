"""Persistence ports for opt-in synthetic guest registration."""

from pathlib import Path

DDL = Path(__file__).with_name("guest_claims.sql").read_text(encoding="utf-8")


def ensure(connection):
    # Runs inside the caller's single write transaction; executescript commits.
    for statement in DDL.split(";"):
        if statement.strip():
            connection.execute(statement)


def present(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'demo_guest_claims'"
    ).fetchone() is not None


def invite(connection, business, staff, appointment, customer, digest, expires):
    ensure(connection)
    connection.execute(
        """INSERT INTO demo_guest_claims
           (business_id,staff_id,appointment_id,guest_id,token_hash,expires_at)
           VALUES (?,?,?,?,?,?)""", (business, staff, appointment, customer, digest, expires))


def lookup(connection, business, staff, digest):
    if not present(connection):
        return None
    return connection.execute(
        """SELECT c.*, g.phone, g.name, g.customer_type, g.is_active,
                  a.customer_id AS current_customer, a.status, a.updated_at
           FROM demo_guest_claims c
           JOIN businesses b ON b.id=c.business_id AND b.is_active=1
           JOIN customers g ON (g.business_id,g.id)=(c.business_id,c.guest_id)
           JOIN appointments a ON (a.business_id,a.id)=(c.business_id,c.appointment_id)
           WHERE c.business_id=? AND c.staff_id=? AND c.token_hash=?""",
        (business, staff, digest)).fetchone()


def save_challenge(connection, scope, *, tag, until):
    connection.execute(
        """UPDATE demo_guest_claims SET code_tag=?, code_until=?, remaining=5, sends=sends+1
           WHERE business_id=? AND staff_id=? AND token_hash=?""", (tag, until, *scope))


def failed_challenge(connection, scope):
    connection.execute(
        """UPDATE demo_guest_claims SET remaining=remaining-1
           WHERE business_id=? AND staff_id=? AND token_hash=? AND remaining>0""", scope)


def create_demo_account(connection, business, customer, selector, secret_hash):
    return connection.execute(
        """INSERT INTO customer_accounts (business_id,customer_id,username,password_hash)
           VALUES (?,?,?,?)""", (business, customer, selector, secret_hash)).lastrowid


def attach_appointment(connection, row, account_id, customer_id, revision, created):
    changed = connection.execute(
        """UPDATE appointments SET customer_id=?,updated_at=?
           WHERE business_id=? AND id=? AND customer_id=? AND status='BOOKED'""",
        (customer_id, revision, row["business_id"], row["appointment_id"], row["guest_id"])).rowcount
    if changed != 1:
        return False
    connection.execute(
        """UPDATE demo_guest_claims SET account_id=?, claimed_customer_id=?, created_account=?,
               code_tag=NULL, code_until=NULL, remaining=0
           WHERE business_id=? AND appointment_id=?""",
        (account_id, customer_id, int(created), row["business_id"], row["appointment_id"]))
    return True


def demo_accounts(connection, business, *, selector=None, account_id=None):
    if not present(connection):
        return []
    return connection.execute(
        """SELECT DISTINCT a.id,a.customer_id,a.username,a.password_hash
           FROM customer_accounts a
           JOIN demo_guest_claims c ON (c.business_id,c.account_id,c.claimed_customer_id)
               =(a.business_id,a.id,a.customer_id)
           JOIN customers u ON (u.business_id,u.id)=(a.business_id,a.customer_id)
           JOIN customers g ON (g.business_id,g.id)=(c.business_id,c.guest_id)
           WHERE c.created_account=1 AND a.business_id=? AND
                 u.customer_type='REGISTERED' AND g.customer_type='GUEST'
                 AND (? IS NULL OR a.username=?) AND (? IS NULL OR a.id=?)""",
        (business, selector, selector, account_id, account_id)).fetchall()
