"""Shared HTTP calendar date and cursor validation."""

from base64 import urlsafe_b64encode, b64decode
from datetime import date, datetime
import json
import re

from app.api.auth_dependencies import AuthHTTPError


def calendar_date(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value or ""):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise AuthHTTPError(422, "INVALID_REQUEST")


def encode_cursor(scope, key):
    return urlsafe_b64encode(json.dumps([scope, key], separators=(",", ":")).encode()).decode().rstrip("=")


def cursor_key(value, scope):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", value):
        raise AuthHTTPError(422, "INVALID_REQUEST")
    try:
        bound, key = json.loads(b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True))
        start, identifier = key
        parsed = datetime.fromisoformat(start)
        if (bound != scope or parsed.tzinfo is not None or type(identifier) is not int
                or not 0 < identifier <= 2**63 - 1 or encode_cursor(scope, (start, identifier)) != value):
            raise ValueError
    except (TypeError, ValueError, RecursionError):
        raise AuthHTTPError(422, "INVALID_REQUEST") from None
    return start, identifier
