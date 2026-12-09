"""Read-only calendar for an individual verified staff account."""

from datetime import datetime

from app.db import repositories, staff_moves
from app.db.database import read_snapshot


from app.services.staff_moves import StaffMembershipRequired, move_version


def read_staff_calendar(connection, *, business_id, user_id, start, end, limit, after=None, expected_staff_id=None, clock_ready=False):
    """Read a scoped calendar page. Caller supplies verified account identity.

    This service accepts validated calendar parameters but never an externally
    selected staff ID. It has no write capability or owner-detail projection.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("INVALID_CALENDAR_LIMIT")
    with read_snapshot(connection):
        staff_id = repositories.get_active_staff_membership_id(
            connection, business_id=business_id, user_id=user_id)
        if staff_id is None or (expected_staff_id is not None and staff_id != expected_staff_id):
            raise StaffMembershipRequired()
        generation = staff_moves.grant_generation(connection, business_id, staff_id, user_id) if clock_ready else None
        now = datetime.now() if generation is not None else None
        rows = repositories.get_owner_appointment_rows(
            connection, business_id, staff_id=staff_id, start=start, end=end,
            limit=limit + 1, after=after, include_revision=generation is not None)
        grouped = {row["appointment_id"]: [] for row in rows[:limit]}
        for item in repositories.get_owner_appointment_items(connection, business_id, list(grouped)):
            grouped[item["appointment_id"]].append(item["service_name"])
        appointments = [{
            "appointment_id": row["appointment_id"],
            "customer_name": row["customer_name"],
            "start_datetime": row["start_datetime"],
            "end_datetime": row["end_datetime"],
            "status": row["status"],
            "service_names": grouped[row["appointment_id"]],
            **({"move_version": move_version(business_id, user_id, generation, row)}
               if now is not None and row["status"] == "BOOKED" and datetime.fromisoformat(row["start_datetime"]) > now else {}),
        } for row in rows[:limit]]
        next_key = (rows[limit - 1]["start_datetime"], rows[limit - 1]["appointment_id"]) if len(rows) > limit else None
        return appointments, next_key
