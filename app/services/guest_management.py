"""Appointment-specific management backed by existing customer domain rules.

Called only from the synthetic viewer's verified session transaction. No
customer account principal, public ID, or booking attempt grants authority.
"""
from datetime import date, datetime

from app.db import repositories
from app.services import customer_cancellation as cancellation, customer_rescheduling as rescheduling, guest_view
from app.services.appointments import AppointmentBookingError, AppointmentService


def execute(db, grant, authorize, action, data, version):
    business, customer, appointment = (grant[k] for k in ('business_id', 'customer_id', 'appointment_id'))
    now = guest_view.business_now
    if action == 'preview':
        rows = repositories.get_customer_appointment_rows(
            db, business, customer, appointment_id=appointment, include_revision=True)
        if not rows:
            raise guest_view.GuestManagementDenied()
        row, = rows
        policy = cancellation.cancellation_policy(db, business)
        civil = now()
        cancel = cancellation.cancellation_preview(business, customer, row, policy, civil, clock_ready=True)
        move = rescheduling.rescheduling_preview(business, customer, row, policy, civil, clock_ready=True)
        if move['state'] == 'available':
            # Use the same staff/service/snapshot eligibility check as slots
            # and commit; no alternate barber or current-price quote.
            try:
                rescheduling.validate_move(db, business, customer, appointment, move['version'], now=now)
            except AppointmentBookingError as error:
                if error.code not in ('STAFF_NOT_FOUND', 'BOOKED_SERVICE_INACTIVE', 'CUSTOMER_RESCHEDULING_CLOSED'):
                    raise
                move = {'state': 'contact', 'version': None}
        result = {'start_datetime': row['start_datetime'], 'cancel': cancel, 'move': move,
                  'cutoff_hours': policy.hours, 'contact_phone': cancellation.business_contact_phone(db, business)}
        return authorize(), result
    appointments = AppointmentService(db, now_provider=now)
    if action == 'slots':
        result = rescheduling.slots_locked(db, business, customer, appointments, appointment,
                                           version, date.fromisoformat(data.date), now=now)
        return authorize(), result
    if action == 'cancel':
        cancellation.cancel_locked(db, business, customer, appointment, version,
                                   now=now, authorize_commit=authorize)
    elif action == 'move':
        rescheduling.move_locked(db, business, customer, appointments, appointment, version,
                                 datetime.fromisoformat(data.start_datetime), now=now, authorize_commit=authorize)
    else:
        raise RuntimeError('Unknown guest management action')
    # No receipt fields are returned by mutations; a new proof is needed
    # after cancellation, and current session read resolves a move.
    return 0, {'saved': True}
