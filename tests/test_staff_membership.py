"""Staff membership is scoped and re-resolved using the canonical schema."""

import pytest

from app.db.repositories import get_active_staff_membership_id
from app.services.staff_calendar import StaffMembershipRequired, read_staff_calendar


@pytest.fixture
def teams(test_database):
    connection = test_database
    connection.executemany(
        "INSERT INTO businesses (id, business_name) VALUES (?, ?)",
        [(1, "Salon A"), (2, "Salon B")],
    )
    connection.executemany(
        """INSERT INTO users (id, business_id, username, password_hash, role)
           VALUES (?, ?, ?, 'synthetic-not-a-credential', ?)""",
        [(1, 1, "yael", "STAFF"), (2, 2, "yael", "STAFF"),
         (3, 1, "owner", "OWNER"), (4, 1, "invite", "STAFF"),
         (5, 1, "manager", "MANAGER"), (6, 1, "nadav", "STAFF")],
    )
    connection.executemany(
        "INSERT INTO staff (id, business_id, user_id, name) VALUES (?, ?, ?, ?)",
        [(10, 1, 1, "Yael A"), (20, 2, 2, "Yael B"), (30, 1, 3, "Owner"),
         (50, 1, 5, "Manager"), (60, 1, 6, "Nadav")],
    )
    return connection


@pytest.mark.parametrize(("business", "user", "resolved"), [
    (1, 1, 10), (2, 2, 20), (1, 6, 60),
    (1, 2, None), (2, 1, None), (3, 1, None), (1, 99, None),
    (1, 3, None), (1, 4, None), (1, 5, None), (0, 1, None), (1, -1, None),
    (True, 1, None), (1, True, None), ("1", 1, None), (1, "1", None),
])
def test_membership_uses_employee_role_and_matching_business(teams, business, user, resolved):
    assert get_active_staff_membership_id(teams, business_id=business, user_id=user) == resolved


@pytest.mark.parametrize("change", [
    "UPDATE users SET is_active = 0 WHERE id = 1",
    "UPDATE staff SET is_active = 0 WHERE id = 10",
    "UPDATE businesses SET is_active = 0 WHERE id = 1",
    "UPDATE staff SET user_id = NULL WHERE id = 10",
    "UPDATE users SET role = 'MANAGER' WHERE id = 1",
])
def test_staff_membership_is_checked_again_after_access_changes(teams, change):
    assert get_active_staff_membership_id(teams, business_id=1, user_id=1) == 10
    teams.execute(change)
    assert get_active_staff_membership_id(teams, business_id=1, user_id=1) is None
    assert get_active_staff_membership_id(teams, business_id=2, user_id=2) == 20


@pytest.fixture
def calendar(teams):
    teams.executemany(
        """INSERT INTO customers (id, business_id, name, customer_type, phone)
           VALUES (?, ?, ?, 'GUEST', ?)""",
        [(1, 1, "Shop A customer", "5551234567"), (2, 2, "Shop B customer", "5557654321")],
    )
    teams.execute(
        """INSERT INTO services (id, business_id, name, default_duration_minutes, default_price)
           VALUES (1, 1, 'Cut', 30, 70)""",
    )
    teams.executemany(
        """INSERT INTO appointments (id, business_id, customer_id, staff_id,
                                     start_datetime, end_datetime, status, notes)
           VALUES (?, ?, ?, ?, ?, ?, 'BOOKED', 'Private owner note')""",
        [(8, 1, 1, 10, "2026-12-10T10:00", "2026-12-10T10:30"),
         (9, 1, 1, 10, "2026-12-10T11:30", "2026-12-10T12:00"),
         (10, 1, 1, 60, "2026-12-10T10:15", "2026-12-10T10:45"),
         (11, 2, 2, 20, "2026-12-10T10:15", "2026-12-10T10:45"),
         (12, 1, 1, 10, "2026-12-11T10:00", "2026-12-11T10:30")],
    )
    teams.execute(
        """INSERT INTO appointment_items (business_id, appointment_id, service_id,
                                           service_name, duration_minutes, price)
           VALUES (1, 8, 1, 'Booked cut', 30, 65)""",
    )
    teams.commit()
    return teams


def read_calendar(connection, business_id, user_id, *, limit=10, after=None):
    return read_staff_calendar(connection, business_id=business_id, user_id=user_id,
                               start="2026-12-10T00:00", end="2026-12-11T00:00",
                               limit=limit, after=after)


def test_calendar_filters_before_paging_and_projects_only_staff_fields(calendar):
    rows, cursor = read_calendar(calendar, 1, 1, limit=1)
    assert rows == [{
        "appointment_id": 8, "customer_name": "Shop A customer",
        "start_datetime": "2026-12-10T10:00", "end_datetime": "2026-12-10T10:30",
        "status": "BOOKED", "service_names": ["Booked cut"],
    }]
    assert cursor == ("2026-12-10T10:00", 8)
    rows, cursor = read_calendar(calendar, 1, 1, limit=1, after=cursor)
    assert [row["appointment_id"] for row in rows] == [9]
    assert cursor is None
    assert [row["appointment_id"] for row in read_calendar(calendar, 1, 6)[0]] == [10]
    assert [row["appointment_id"] for row in read_calendar(calendar, 2, 2)[0]] == [11]


@pytest.mark.parametrize(("business", "user"), [(1, 2), (2, 1), (1, 3), (1, 4)])
def test_unrelated_account_cannot_read_a_staff_calendar(calendar, business, user):
    with pytest.raises(StaffMembershipRequired):
        read_calendar(calendar, business, user)


def test_revoked_membership_cannot_continue_a_calendar_page(calendar):
    _, cursor = read_calendar(calendar, 1, 1, limit=1)
    calendar.execute("UPDATE staff SET is_active = 0 WHERE id = 10")
    calendar.commit()
    with pytest.raises(StaffMembershipRequired):
        read_calendar(calendar, 1, 1, after=cursor)
