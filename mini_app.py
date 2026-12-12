"""Validate untrusted Telegram Mini App messages and signed display snapshots."""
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


def credits(n, sign=False):
    """'1 кредит 🪙', '2 кредита 🪙', '5 кредитов 🪙' with correct Russian declension."""
    n = int(n)
    a = abs(n)
    if 11 <= a % 100 <= 14 or a % 10 in (0, 5, 6, 7, 8, 9):
        word = "кредитов"
    elif a % 10 == 1:
        word = "кредит"
    else:
        word = "кредита"
    return f"{n:+d}" if sign else f"{n}", word


def credits_text(n, sign=False):
    num, word = credits(n, sign)
    return f"{num} {word} 🪙"


def _payload_key(bot_token):
    import hashlib
    import hmac
    return hmac.new(b"MiniAppProfile", bot_token.encode(), hashlib.sha256).digest()


def build_profile_url(base_url, profile, bot_token, *, now=None):
    """Return base_url with a signed ?data=<b64url json>&sig=<hmac> profile payload.

    The page is static (GitHub Pages) and has no server, so the bot embeds the
    user's profile (name, username, balance, tariffs, models) into the URL it
    opens through WebAppInfo(url=...). The signature lets the bot detect tampering;
    the frontend only displays the data, all charges are re-checked server-side.
    """
    import base64
    import hashlib
    import hmac
    import time
    from urllib.parse import parse_qsl, urlencode, urlunsplit

    base = safe_webapp_url(base_url)
    if not base or not bot_token:
        return None
    body = dict(profile, ts=int(time.time() if now is None else now))
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    data = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    sig = hmac.new(_payload_key(bot_token), data.encode(), hashlib.sha256).hexdigest()[:32]
    parts = urlsplit(base)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("data", "sig")]
    query += [("data", data), ("sig", sig)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def verify_profile_payload(data, sig, bot_token, *, max_age=None, now=None):
    """Check a payload produced by build_profile_url; returns the dict or raises ValueError."""
    import base64
    import hashlib
    import hmac
    import time

    if not isinstance(data, str) or not isinstance(sig, str) or not bot_token:
        raise ValueError("Invalid profile payload")
    expected = hmac.new(_payload_key(bot_token), data.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected, sig):
        raise ValueError("Bad profile signature")
    try:
        body = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
    except (ValueError, UnicodeError):
        raise ValueError("Invalid profile payload")
    if not isinstance(body, dict):
        raise ValueError("Invalid profile payload")
    if max_age is not None and not 0 <= (time.time() if now is None else now) - int(body.get("ts", 0)) <= max_age:
        raise ValueError("Stale profile payload")
    return body


def parse_payload(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 8192:
        raise ValueError("Invalid mini app payload size")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Invalid mini app payload")
    action = data.get("action")
    auth_fields = {"init_data"}
    if "profile_data" in data or "profile_sig" in data:
        if not isinstance(data.get("profile_data"), str) or not isinstance(data.get("profile_sig"), str):
            raise ValueError("Invalid signed profile")
        if not 0 < len(data["profile_data"]) <= 6500 or len(data["profile_sig"]) != 32:
            raise ValueError("Invalid signed profile size")
        auth_fields |= {"profile_data", "profile_sig"}
    if not isinstance(data.get("init_data"), str):
        raise ValueError("Invalid initData")
    if action in ("open_chat", "open_profile") and set(data) == {"action"} | auth_fields:
        return data
    if action == "topup" and set(data) == {"action", "package"} | auth_fields:
        from payments import PACKAGES
        if isinstance(data["package"], str) and data["package"] in PACKAGES:
            return data
    if action == "preview" and set(data) in ({"action", "prompt", "ratio"} | auth_fields,
                                             {"action", "prompt", "ratio", "model"} | auth_fields):
        prompt, ratio = data["prompt"], data["ratio"]
        from models_catalog import IMAGE
        model = data.get("model")
        if (isinstance(prompt, str) and 1 <= len(prompt.strip()) <= 1000 and ratio in ("1:1", "16:9", "9:16")
                and (model is None or model in {s.key for s in IMAGE})):
            out = {"action": action, "prompt": prompt.strip(), "ratio": ratio, **{key: data[key] for key in auth_fields}}
            if model:
                out["model"] = model
            return out
    if action == "generate" and set(data) == {"action", "type", "model", "prompt"} | auth_fields:
        from models_catalog import IMAGE, VIDEO
        kind, model, prompt = data["type"], data["model"], data["prompt"]
        pool = {"photo": IMAGE, "video": VIDEO}.get(kind) if isinstance(kind, str) else None
        if (pool and isinstance(model, str) and model in {s.key for s in pool}
                and isinstance(prompt, str) and 1 <= len(prompt.strip()) <= 1000):
            return {"action": action, "type": kind, "model": model, "prompt": prompt.strip(),
                    **{key: data[key] for key in auth_fields}}
    raise ValueError("Unsupported mini app action")


def verify_webapp_sender(payload, sender_id, bot_token, *, now=None):
    """Authenticate private-chat web_app_data; sender_id comes from Telegram, not JSON.
    
    KeyboardButton launches may have empty initData. Only in that case accept
    a fresh bot-signed profile bound to the authenticated Telegram sender.
    The profile authorizes no price, balance, or payment result.
    """
    if payload["init_data"]:
        uid = verify_init_data(payload["init_data"], bot_token, now=now)
    else:
        body = verify_profile_payload(payload.get("profile_data"), payload.get("profile_sig"),
                                      bot_token, max_age=3600, now=now)
        uid = body.get("id")
    if type(uid) is not int or uid != sender_id:
        raise ValueError("Mini App sender mismatch")
    return uid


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
