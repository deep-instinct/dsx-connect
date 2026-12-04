"""Authenticated, identity/operation-bound Graph continuation state."""
import base64
import hashlib
import hmac
import json


class InvalidCursor(ValueError):
    pass


def encode_cursor(state, binding, key):
    body = json.dumps({"v": 1, "binding": binding, "state": state}, separators=(",", ":")).encode()
    signature = hmac.new(key.encode(), body, hashlib.sha256).digest()
    value = base64.urlsafe_b64encode(signature + body).decode()
    if len(value) > 262144:
        raise InvalidCursor("cursor_state_too_large")
    return value


def decode_cursor(cursor, binding, key):
    try:
        if len(cursor) > 262144:
            raise ValueError()
        raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
        signature, body = raw[:32], raw[32:]
        if not hmac.compare_digest(signature, hmac.new(key.encode(), body, hashlib.sha256).digest()):
            raise ValueError()
        payload = json.loads(body)
        if payload["v"] != 1 or payload["binding"] != binding:
            raise ValueError()
        return payload["state"]
    except (ValueError, KeyError, TypeError):
        raise InvalidCursor("invalid_cursor") from None
