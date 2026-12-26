"""Additive development tables; reads do not migrate or mutate descriptors."""

from pathlib import Path
from app.db.staff_invites import membership_filter

DDL = Path(__file__).with_suffix(".sql").read_text().strip().split(";")[:-1]


def ensure_tables(connection):
    for statement in DDL:
        connection.execute(statement)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_staff_move_audit_business ON staff_move_audit(business_id,id DESC)")


def _exists(connection, table):
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def grant_generation(connection, business_id, staff_id, user_id):
    if not _exists(connection, "staff_move_grants"):
        return None
    result = connection.execute(
        "SELECT generation FROM staff_move_grants WHERE business_id=? AND staff_id=? AND user_id=? AND enabled=1",
        (business_id, staff_id, user_id),
    ).fetchone()
    return result["generation"] if result else None


def _member_query(connection, business_id, where, params, limit):
    # where is a fixed predicate chosen by the two internal callers; all
    # variable inputs are SQL parameters.
    stored = _exists(connection, "staff_move_grants")
    join = ("LEFT JOIN staff_move_grants g ON g.business_id=s.business_id AND g.staff_id=s.id AND g.user_id=u.id"
            if stored else "")
    enabled = "COALESCE(g.enabled, 0)" if stored else "0"
    generation = "COALESCE(g.generation, 0)" if stored else "0"
    return connection.execute(
        f"""SELECT s.id AS staff_id, s.name AS staff_name, u.id AS user_id,
                   {enabled} AS enabled, {generation} AS generation
            FROM staff s JOIN users u ON u.business_id=s.business_id AND u.id=s.user_id
            {join}
            WHERE s.business_id=? AND {membership_filter(connection)} AND u.role='STAFF' AND u.is_active=1
            {where}
            ORDER BY s.id LIMIT ?""", (business_id, *params, limit))


def list_members(connection, business_id, *, after, limit):
    return _member_query(connection, business_id, "AND s.id > ?", (after,), limit).fetchall()


def find_member(connection, business_id, staff_id):
    return _member_query(connection, business_id, "AND s.id = ?", (staff_id,), 1).fetchone()


def set_grant(connection, business_id, staff_id, user_id, enabled):
    connection.execute(
        """INSERT INTO staff_move_grants (business_id,staff_id,user_id,enabled,generation) VALUES(?,?,?,?,1)
        ON CONFLICT (business_id,staff_id) DO UPDATE SET user_id=excluded.user_id, enabled=excluded.enabled,
        generation=staff_move_grants.generation+1
        WHERE staff_move_grants.user_id!=excluded.user_id OR staff_move_grants.enabled!=excluded.enabled""",
        (business_id, staff_id, user_id, enabled))


def record_move(connection, business_id, appointment_id, staff_id, user_id, name, old_start, new_start):
    connection.execute(
        """INSERT INTO staff_move_audit
           (business_id,appointment_id,staff_id,user_id,staff_name,previous_start,new_start) VALUES (?,?,?,?,?,?,?)""",
        (business_id, appointment_id, staff_id, user_id, name, old_start, new_start))


def recent_moves(connection, business_id):
    if not _exists(connection, "staff_move_audit"):
        return []
    return [dict(row) for row in connection.execute(
        """SELECT id AS notice_id,appointment_id,staff_name,previous_start,new_start FROM staff_move_audit
           WHERE business_id=? ORDER BY id DESC LIMIT 20""", (business_id,))]
