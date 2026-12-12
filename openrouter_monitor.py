"""Background watchdog for the OpenRouter balance: hourly check, throttled admin alerts."""
import asyncio
import json
import logging
import os
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import aiohttp

CREDITS_URL = "https://openrouter.ai/api/v1/credits"
KEY_URL = "https://openrouter.ai/api/v1/auth/key"
CHECK_INTERVAL = 3600          # seconds between balance checks
ALERT_COOLDOWN = 6 * 3600      # at most one alert per 6 hours
DEFAULT_THRESHOLD = Decimal("10")

_last = {"balance": None}      # last known balance, reused by /stats when the API is unreachable


def _proxy():
    value = (os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or "").strip()
    return value if value and urlsplit(value).scheme in ("http", "https") else None


def threshold_usd():
    try:
        value = Decimal(os.getenv("OPENROUTER_LOW_BALANCE_USD", "").strip() or DEFAULT_THRESHOLD)
    except InvalidOperation:
        return DEFAULT_THRESHOLD
    return value if value >= 0 else DEFAULT_THRESHOLD


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def parse_balance(url, payload):
    """Remaining USD from /credits (total_credits - total_usage) or /auth/key (limit_remaining); None if unknown."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return None
    if url == CREDITS_URL:
        total, used = _number(data.get("total_credits")), _number(data.get("total_usage"))
        return total - used if total is not None and used is not None else None
    return _number(data.get("limit_remaining"))


async def _get(session, url, api_key):
    async with session.get(url, headers={"Authorization": f"Bearer {api_key}"}, proxy=_proxy(),
                           allow_redirects=False) as response:
        if response.status != 200:
            raise ValueError(f"OpenRouter HTTP {response.status}")
        return json.loads(await response.text())


async def fetch_balance(api_key):
    """Remaining OpenRouter balance in USD, or None when neither endpoint reports it. Never raises."""
    log = logging.getLogger(__name__)
    timeout = aiohttp.ClientTimeout(total=20, connect=10)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        for url in (CREDITS_URL, KEY_URL):
            try:
                balance = parse_balance(url, await _get(session, url, api_key))
            except Exception as error:
                log.warning("OpenRouter balance fetch failed (%s): %s", url.rsplit("/", 1)[-1], type(error).__name__)
                continue
            if balance is not None:
                _last["balance"] = balance
                return balance
    return None


def should_alert(balance, threshold, last_alert, now, cooldown=ALERT_COOLDOWN):
    """Alert when the balance is below the threshold and no alert went out in the last `cooldown` seconds."""
    if balance is None or balance >= threshold:
        return False
    return last_alert is None or now - last_alert >= cooldown


def alert_text(balance, threshold):
    return (f"🚨 Низкий баланс AI-провайдера: ${balance:.2f} (порог ${threshold:.2f}).\n"
            "Пополни счёт, иначе генерации перестанут работать.")


async def check_once(api_key, notify, state, *, fetch=fetch_balance, clock=time.monotonic):
    """One check; `notify(text)` delivers the alert. state['last_alert'] holds the throttle timestamp."""
    balance = await fetch(api_key)
    threshold = threshold_usd()
    now = clock()
    if should_alert(balance, threshold, state.get("last_alert"), now):
        state["last_alert"] = now
        await notify(alert_text(balance, threshold))
        return True
    return False


async def monitor_loop(api_key, notify, *, interval=CHECK_INTERVAL):
    """Run forever (cancel to stop); an error in one round never kills the loop."""
    state = {}
    while True:
        try:
            await check_once(api_key, notify, state)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logging.getLogger(__name__).warning("OpenRouter monitor round failed: %s", type(error).__name__)
        await asyncio.sleep(interval)
