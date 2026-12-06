"""Shared optimistic concurrency tokens for appointment mutations."""

from datetime import datetime, timedelta
import hashlib
import json
import re

from app.services.booking_confirmation import BookingConfigurationError


def next_revision(revision, utc_now):
    try:
        return max(utc_now, revision + timedelta(microseconds=1)).isoformat(sep=" ", timespec="microseconds")
    except OverflowError:
        raise BookingConfigurationError() from None


def appointment_etag(business_id, revision, detail):
    encoded = json.dumps([business_id, revision, detail], sort_keys=True, ensure_ascii=True,
                         separators=(",", ":"), allow_nan=False).encode()
    return '"' + hashlib.sha256(encoded).hexdigest() + '"'


def parse_revision(value):
    try:
        revision = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise BookingConfigurationError() from None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?", value) is None:
        raise BookingConfigurationError()
    return revision
