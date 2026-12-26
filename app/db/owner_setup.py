"""Persistence for the owner setup draft and the existing scheduling tables."""

import json

from app.db.repositories import get_development_fixture_snapshot

CREATE = """
CREATE TABLE IF NOT EXISTS owner_setup (
    business_id INTEGER PRIMARY KEY REFERENCES businesses(id),
    revision INTEGER NOT NULL CHECK(revision > 0),
    draft TEXT NOT NULL,
    first_opening INTEGER NOT NULL CHECK(first_opening IN (0,1)),
    published_snapshot TEXT
)
"""
MUTABLE_FIXTURE_KEYS = frozenset({
    "staff", "services", "staff_services", "business_working_hours", "working_hours",
})


def _rows(connection, sql, business_id):
    return [dict(row) for row in connection.execute(sql, (business_id,))]


def read_setup(connection, business_id):
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_setup'").fetchone():
        return None
    return connection.execute("SELECT revision,draft,published_snapshot,first_opening FROM owner_setup WHERE business_id=?",
                              (business_id,)).fetchone()


def save(connection, business_id, revision, draft, snapshot, *, first_opening):
    connection.execute(CREATE)
    connection.execute("""
        INSERT INTO owner_setup (business_id, revision, draft, published_snapshot, first_opening) VALUES (?,?,?,?,?)
        ON CONFLICT(business_id) DO UPDATE SET revision=excluded.revision,
            draft=excluded.draft, published_snapshot=excluded.published_snapshot,
            first_opening=max(owner_setup.first_opening, excluded.first_opening)
    """, (business_id, revision, json.dumps(draft, ensure_ascii=False),
          json.dumps(snapshot, ensure_ascii=False) if snapshot is not None else None, first_opening))


CREATE_GATE = """
CREATE TABLE IF NOT EXISTS public_booking_gate (
    business_id INTEGER PRIMARY KEY REFERENCES owner_setup(business_id),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
)
"""


def booking_open(connection, business_id):
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='public_booking_gate'").fetchone():
        return None
    row = connection.execute("SELECT enabled FROM public_booking_gate WHERE business_id=?", (business_id,)).fetchone()
    return bool(row[0]) if row else None


def set_booking_open(connection, business_id, enabled):
    connection.execute(CREATE_GATE)
    connection.execute("""
        INSERT INTO public_booking_gate (business_id, enabled) VALUES (?,?)
        ON CONFLICT(business_id) DO UPDATE SET enabled=excluded.enabled
    """, (business_id, enabled))


def staff_exists(connection, business_id, staff_id):
    return connection.execute("SELECT 1 FROM staff WHERE business_id=? AND id=?", (business_id, staff_id)).fetchone() is not None


def stop_staff_bookings(connection, business_id, staff_id):
    return connection.execute("""UPDATE staff SET is_active=0
        WHERE business_id=? AND id=? AND is_active=1""", (business_id, staff_id)).rowcount == 1


def active_staff_keys(connection, business_id):
    return [str(row[0]) for row in connection.execute(
        "SELECT id FROM staff WHERE business_id=? AND is_active=1 ORDER BY id", (business_id,))]


def booking_stop_supported_staff_keys(connection, business_id, *, separated_membership):
    """Active cards whose booking stop cannot revoke a legacy STAFF identity."""
    return [str(row[0]) for row in connection.execute("""
        SELECT s.id FROM staff s
        WHERE s.business_id=? AND s.is_active=1
          AND (? OR s.user_id IS NULL OR EXISTS (
              SELECT 1 FROM users u
              WHERE u.business_id=s.business_id AND u.id=s.user_id AND u.role='OWNER'
          ))
        ORDER BY s.id
    """, (business_id, int(separated_membership)))]


def has_active_staff(connection, business_id):
    return connection.execute("SELECT 1 FROM staff WHERE business_id=? AND is_active=1 LIMIT 1",
                              (business_id,)).fetchone() is not None


def overrides(connection, business_id):
    # Rows with preserved staff-specific terms may be reinstated by a draft assignment.
    return _rows(connection, """SELECT service_id, staff_id, duration_minutes, price
        FROM staff_services WHERE business_id=? AND (duration_minutes IS NOT NULL OR price IS NOT NULL)
        ORDER BY service_id,staff_id""", business_id)


def profile(connection, business_id):
    return dict(connection.execute("""
        SELECT coalesce(nullif(display_name,''),business_name) AS name, coalesce(phone,'') AS phone
        FROM businesses WHERE id=?
    """, (business_id,)).fetchone())


def breaks(connection, business_id):
    return _rows(connection, """SELECT b.staff_id,b.day_of_week,b.start_time,b.end_time
        FROM schedule_breaks b JOIN staff s ON s.id=b.staff_id WHERE s.business_id=?
        ORDER BY b.staff_id,b.day_of_week,b.start_time,b.end_time""", business_id)


def blocks(connection, business_id):
    return _rows(connection, """SELECT staff_id,start_datetime,end_datetime,coalesce(reason,'') AS reason
        FROM schedule_blocks WHERE business_id=? ORDER BY start_datetime,end_datetime,staff_id,id""", business_id)


def managed_snapshot(connection, business_id, fixture=None):
    if fixture is None:
        fixture = get_development_fixture_snapshot(connection, business_id)
    return {**{key: fixture[key] for key in MUTABLE_FIXTURE_KEYS},
            "profile": profile(connection, business_id), "breaks": breaks(connection, business_id),
            "blocks": blocks(connection, business_id)}


def configuration(connection, business_id):
    """Adapt live canonical rows to the editor; keep existing IDs as strings on the wire."""
    source = managed_snapshot(connection, business_id)
    def hours(rows):
        return [dict(day=row["day_of_week"], start=row["start_time"], end=row["end_time"])
                for row in rows if row["is_working_day"]]
    return {
        **source["profile"],
        "hours": hours(source["business_working_hours"]),
        "staff": [
            dict(key=str(row["id"]), name=row["name"], active=bool(row["is_active"]),
                 hours=hours(r for r in source["working_hours"] if r["staff_id"] == row["id"]),
                 breaks=[dict(day=b["day_of_week"],start=b["start_time"],end=b["end_time"])
                         for b in source["breaks"] if b["staff_id"] == row["id"]])
            for row in source["staff"]
        ],
        "services": [
            dict(key=str(row["id"]), name=row["name"], duration=row["default_duration_minutes"],
                 cents=round(row["default_price"] * 100), active=bool(row["is_active"]),
                 staff=[str(s["staff_id"]) for s in source["staff_services"]
                        if s["service_id"] == row["id"] and s["is_active"]])
            for row in source["services"]
        ],
        "blocks": [dict(staff=str(b["staff_id"]) if b["staff_id"] is not None else None,
                        start=b["start_datetime"],end=b["end_datetime"],reason=b["reason"])
                   for b in source["blocks"]],
    }


def apply(connection, business_id, config):
    """Apply a validated full configuration inside a caller-owned write transaction."""
    connection.execute("UPDATE businesses SET display_name=?,phone=? WHERE id=?",
                       (config.name, config.phone, business_id))
    staff_ids = {}
    for row in config.staff:
        if row.key.isdecimal():
            staff_id = int(row.key)
            connection.execute("UPDATE staff SET name=?,is_active=? WHERE business_id=? AND id=?",
                               (row.name, row.active, business_id, staff_id))
        else:
            staff_id = connection.execute("INSERT INTO staff(business_id,name,is_active) VALUES(?,?,?)",
                                          (business_id, row.name, row.active)).lastrowid
        staff_ids[row.key] = staff_id

    service_ids = {}
    # Service-name uniqueness is per tenant. Temporarily clear renamed keys to allow atomic swaps.
    for row in config.services:
        if row.key.isdecimal():
            connection.execute("UPDATE services SET name=? WHERE business_id=? AND id=? AND name<>?",
                               (f"\x00setup:{row.key}", business_id, int(row.key), row.name))
    for row in config.services:
        values = (row.name, row.duration, row.cents / 100, row.active, business_id)
        if row.key.isdecimal():
            service_id = int(row.key)
            connection.execute("""UPDATE services SET name=?,default_duration_minutes=?,default_price=?,is_active=?
                                  WHERE business_id=? AND id=?""", (*values, service_id))
        else:
            service_id = connection.execute("""INSERT INTO services
                (name,default_duration_minutes,default_price,is_active,business_id) VALUES(?,?,?,?,?)""",
                values).lastrowid
        service_ids[row.key] = service_id

    def replace_hours(table, key, identifier, spans):
        by_day = {r.day: r for r in spans}
        for day in range(7):
            span = by_day.get(day)
            connection.execute(f"""INSERT INTO {table} ({key},day_of_week,is_working_day,start_time,end_time)
                VALUES (?,?,?,?,?) ON CONFLICT ({key},day_of_week) DO UPDATE SET
                is_working_day=excluded.is_working_day,start_time=excluded.start_time,end_time=excluded.end_time""",
                (identifier, day, span is not None, span.start if span else None, span.end if span else None))

    replace_hours("business_working_hours", "business_id", business_id, config.hours)
    for row in config.staff:
        staff_id = staff_ids[row.key]
        replace_hours("working_hours", "staff_id", staff_id, row.hours)
        connection.execute("DELETE FROM schedule_breaks WHERE staff_id=?", (staff_id,))
        connection.executemany("INSERT INTO schedule_breaks(staff_id,day_of_week,start_time,end_time) VALUES(?,?,?,?)",
                               [(staff_id, b.day, b.start, b.end) for b in row.breaks])
    connection.execute("UPDATE staff_services SET is_active=0 WHERE business_id=?", (business_id,))
    for row in config.services:
        connection.executemany("""INSERT INTO staff_services(business_id,staff_id,service_id,is_active) VALUES(?,?,?,1)
            ON CONFLICT(business_id,staff_id,service_id) DO UPDATE SET is_active=1""",
            [(business_id, staff_ids[key], service_ids[row.key]) for key in row.staff])
    connection.execute("DELETE FROM schedule_blocks WHERE business_id=?", (business_id,))
    connection.executemany("""INSERT INTO schedule_blocks(business_id,staff_id,start_datetime,end_datetime,reason)
                              VALUES(?,?,?,?,?)""",
                           [(business_id, staff_ids[b.staff] if b.staff else None, b.start, b.end, b.reason)
                            for b in config.blocks])
