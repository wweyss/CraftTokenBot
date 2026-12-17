"""USD/RUB rate from the Central Bank of Russia, cached in Redis for 6 hours."""
import json
import logging
import os
from decimal import Decimal

import aiohttp

CBR_URL = "https://www.cbr-xml-daily.ru/daily_json.js"
CACHE_KEY = "cbr:usd_rub"
LAST_KEY = "cbr:usd_rub:last"  # no TTL: last known good value
CACHE_TTL = 6 * 3600
FALLBACK_RATE = Decimal("85.0")

_redis = None
_memory = {"last": None}  # used when Redis is not configured/reachable


def _client():
    global _redis
    url = os.getenv("REDIS_URL", "").strip()
    if _redis is None and url:
        import redis.asyncio as aioredis
        _redis = aioredis.from_url(url, decode_responses=True, socket_timeout=3, socket_connect_timeout=3)
    return _redis


def _valid(value):
    try:
        rate = Decimal(str(value))
    except ArithmeticError:
        return None
    return rate if 1 < rate < 10000 else None


async def _fetch() -> Decimal:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10), trust_env=False) as session:
        async with session.get(CBR_URL, allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"CBR HTTP {response.status}")
            data = json.loads(await response.text())
    valute = data["Valute"]["USD"]
    rate = _valid(Decimal(str(valute["Value"])) / int(valute.get("Nominal") or 1))
    if rate is None:
        raise ValueError("CBR returned an implausible rate")
    return rate


async def get_usd_rub() -> Decimal:
    """Fresh cached rate -> live CBR -> last saved value -> 85.0. Never raises."""
    log = logging.getLogger(__name__)
    redis = None
    try:
        redis = _client()
        if redis is not None:
            cached = _valid(await redis.get(CACHE_KEY) or 0)
            if cached:
                return cached
    except Exception:
        log.warning("redis unavailable for CBR cache")
    try:
        rate = await _fetch()
    except Exception as error:
        log.warning("CBR rate fetch failed: %s", type(error).__name__)
        last = None
        try:
            if redis is not None:
                last = _valid(await redis.get(LAST_KEY) or 0)
        except Exception:
            pass
        return last or _memory["last"] or FALLBACK_RATE
    _memory["last"] = rate
    try:
        if redis is not None:
            await redis.set(CACHE_KEY, str(rate), ex=CACHE_TTL)
            await redis.set(LAST_KEY, str(rate))
    except Exception:
        log.warning("redis unavailable for CBR cache")
    return rate


def last_known() -> Decimal:
    """Synchronous best effort for code that cannot await: the last rate fetched by this process, else the fallback."""
    return _memory["last"] or FALLBACK_RATE


async def refresh_usd_rub() -> Decimal:
    """Admin sync: bypass the 6 h cache, read the CBR now and store it; on a network error keep the last known value."""
    log = logging.getLogger(__name__)
    try:
        rate = await _fetch()
    except Exception as error:
        log.warning("CBR rate refresh failed: %s", type(error).__name__)
        return await get_usd_rub()
    _memory["last"] = rate
    try:
        redis = _client()
        if redis is not None:
            await redis.set(CACHE_KEY, str(rate), ex=CACHE_TTL)
            await redis.set(LAST_KEY, str(rate))
    except Exception:
        log.warning("redis unavailable for CBR cache")
    return rate
