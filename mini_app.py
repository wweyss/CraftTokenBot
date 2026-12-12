"""Validate untrusted Telegram Mini App messages; only local demo actions."""
import json
from urllib.parse import urlsplit


def safe_webapp_url(raw):
    try:
        value = raw.strip()
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and not url.username and not url.password and not url.fragment and not url.hostname.endswith((".local", ".localhost", ".internal")):
            return value
    except (AttributeError, ValueError):
        pass
    return None


def parse_payload(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 8192:
        raise ValueError("Invalid mini app payload size")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Invalid mini app payload")
    action = data.get("action")
    if action in ("open_chat", "open_profile") and set(data) == {"action", "init_data"}:
        return data
    if action == "preview" and set(data) == {"action", "prompt", "ratio", "init_data"}:
        prompt, ratio = data["prompt"], data["ratio"]
        if isinstance(prompt, str) and 1 <= len(prompt.strip()) <= 1000 and ratio in ("1:1", "16:9", "9:16"):
            return {"action": action, "prompt": prompt.strip(), "ratio": ratio, "init_data": data["init_data"]}
    raise ValueError("Unsupported mini app action")


def verify_init_data(init_data, bot_token, *, max_age=3600, now=None):
    """Verify Telegram WebApp initData (HMAC-SHA256, per Telegram docs).

    Returns the authenticated Telegram user id; raises ValueError otherwise.
    """
    import hashlib
    import hmac
    import time
    from urllib.parse import parse_qsl

    if not isinstance(init_data, str) or not 0 < len(init_data) <= 4096 or not bot_token:
        raise ValueError("Invalid initData")
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate initData fields")
    received = fields.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise ValueError("Bad initData signature")
    auth_date = int(fields.get("auth_date", "0"))
    current = time.time() if now is None else now
    if not 0 <= current - auth_date <= max_age:
        raise ValueError("Stale initData")
    user = json.loads(fields.get("user", "null"))
    if not isinstance(user, dict) or not isinstance(user.get("id"), int) or isinstance(user["id"], bool):
        raise ValueError("initData has no user")
    return user["id"]
