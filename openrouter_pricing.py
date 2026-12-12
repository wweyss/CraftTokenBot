"""OpenRouter model catalog + USD price sync, cached in Redis for 6 hours.

Fetches GET /api/v1/models (through HTTPS_PROXY, trust_env=False), keeps the USD tariffs
(pricing.prompt / completion / image / request) and checks that a model slug really exists.
"""
import json
import logging
import os
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import aiohttp

MODELS_URL = "https://openrouter.ai/api/v1/models"
CACHE_KEY = "openrouter:models:v2"  # v2: drops cached zero image prices
CACHE_TTL = 6 * 3600
PRICE_FIELDS = ("prompt", "completion", "image", "request")

_redis = None
_memory = {"data": None, "at": 0.0}


def _proxy():
    value = (os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or "").strip()
    if value and urlsplit(value).scheme in ("http", "https"):
        return value
    return None


def _client():
    global _redis
    url = os.getenv("REDIS_URL", "").strip()
    if _redis is None and url:
        import redis.asyncio as aioredis
        _redis = aioredis.from_url(url, decode_responses=True, socket_timeout=3, socket_connect_timeout=3)
    return _redis


def _usd(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number >= 0 else None


def parse_models(payload) -> dict:
    """{model_id: {prompt, completion, image, request}} with USD strings; bad rows are skipped."""
    out = {}
    rows = payload.get("data") if isinstance(payload, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        pricing = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
        out[row["id"]] = {f: str(v) for f in PRICE_FIELDS if (v := _usd(pricing.get(f))) is not None}
    return out


async def _fetch() -> dict:
    timeout = aiohttp.ClientTimeout(total=20, connect=10)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        async with session.get(MODELS_URL, proxy=_proxy(), allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"OpenRouter models HTTP {response.status}")
            data = parse_models(json.loads(await response.text()))
    if not data:
        raise ValueError("OpenRouter returned an empty catalog")
    return data


async def get_catalog() -> dict | None:
    """Redis cache -> live API -> stale memory copy -> None (callers use catalog fallbacks). Never raises."""
    log = logging.getLogger(__name__)
    redis = None
    try:
        redis = _client()
        if redis is not None:
            cached = await redis.get(CACHE_KEY)
            if cached:
                data = json.loads(cached)
                if isinstance(data, dict) and data:
                    _memory["data"] = data
                    return data
    except Exception:
        log.warning("redis unavailable for OpenRouter catalog cache")
    if redis is None and _memory["data"] and time.monotonic() - _memory["at"] < CACHE_TTL:
        return _memory["data"]  # no Redis configured: keep a 6h in-process cache
    try:
        data = await _fetch()
    except Exception as error:
        log.warning("OpenRouter catalog fetch failed: %s", type(error).__name__)
        return _memory["data"]
    _memory["data"] = data
    _memory["at"] = time.monotonic()
    try:
        if redis is not None:
            await redis.set(CACHE_KEY, json.dumps(data), ex=CACHE_TTL)
    except Exception:
        log.warning("redis unavailable for OpenRouter catalog cache")
    return data


def pick_model(catalog, primary, reserves=()):
    """Return the first slug that exists in the catalog; with no catalog trust `primary`."""
    if catalog is None:
        return primary
    for slug in (primary, *reserves):
        if slug in catalog:
            return slug
    return primary


def token_rates(catalog, slug):
    """(USD/prompt token, USD/completion token) or None if unknown."""
    row = (catalog or {}).get(slug)
    if not row or "prompt" not in row or "completion" not in row:
        return None
    return Decimal(row["prompt"]), Decimal(row["completion"])


def flat_usd(catalog, slug):
    """Per-generation USD from pricing.image or pricing.request (>0), else None."""
    row = (catalog or {}).get(slug) or {}
    for field in ("image", "request"):
        value = _usd(row.get(field))
        if value:
            return value
    return None
