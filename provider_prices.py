"""Live provider price reconciliation (Tokenomics V2.1): OpenRouter, fal.ai and Kie.ai USD tariffs next to the CBR USD/RUB rate.

One snapshot {cbr_usd, synced_at, openrouter, fal, kie, errors} is cached in Redis for 6 hours (like the CBR rate itself); the last good
snapshot is kept without TTL and is used per provider when a live request fails. All requests go through the explicit Xray proxy
(trust_env=False); keys are sent only to their own hosts and never logged.
"""
import html as htmllib
import json
import logging
import os
import re
import time
from decimal import Decimal, InvalidOperation

import aiohttp

import cbr_rate
import openrouter_pricing
from ai_provider import proxy_url

OPENROUTER_URL = "https://openrouter.ai/api/v1/models?output_modalities=all"
FAL_PRICING_URL = "https://api.fal.ai/v1/models/pricing"
KIE_PRICING_URL = "https://kie.ai/pricing"
KIE_CREDIT_USD = Decimal("0.005")
FAL_CHUNK = 50
CACHE_KEY = "provider_prices:v1"
LAST_KEY = "provider_prices:v1:last"   # no TTL: last known good snapshot
CACHE_TTL = 6 * 3600
FAL_UNITS = ("image", "second", "video")

_redis = None
_memory = {"snap": None}
log = logging.getLogger(__name__)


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
    return number if number.is_finite() and number >= 0 else None


def _session():
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25, connect=10), trust_env=False)


# ------------------------------------------------------------------------------------------------ parsers (pure)
def parse_openrouter(payload) -> dict:
    """{slug: {prompt, completion, image}} (USD strings; per token for prompt/completion, per image for image)."""
    rows = openrouter_pricing.parse_models(payload)
    return {slug: {k: v for k, v in row.items() if k in ("prompt", "completion", "image")} for slug, row in rows.items()}


def parse_fal(payload) -> dict:
    """{endpoint_id: {unit_price, unit}} from GET /v1/models/pricing; rows in a non-USD currency or an unknown shape are skipped."""
    rows = payload.get("prices") if isinstance(payload, dict) else payload
    out = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("endpoint_id"), str):
            continue
        price = _usd(row.get("unit_price"))
        if price is None or str(row.get("currency") or "USD").upper() != "USD":
            continue
        out[row["endpoint_id"]] = {"unit_price": str(price), "unit": str(row.get("unit") or "").lower()}
    return out


_TAG = re.compile(r"<[^>]+>")
_CREDITS = re.compile(r"(\d[\d\s,.]*)\s*credits?\b", re.I)


def parse_kie_pricing(page: str) -> dict:
    """{model name (lower case): USD} from the public pricing page: every table row whose cells hold a name and a `N credits`
    figure becomes credits x $0.005 (the lowest figure of the row, i.e. the cheapest SKU). Best effort: an unknown layout gives {}."""
    out = {}
    for row in re.findall(r"<tr\b.*?</tr>", page or "", re.S | re.I):
        cells = [htmllib.unescape(_TAG.sub(" ", c)).strip() for c in re.findall(r"<t[dh]\b.*?</t[dh]>", row, re.S | re.I)]
        cells = [re.sub(r"\s+", " ", c) for c in cells if c.strip()]
        if len(cells) < 2:
            continue
        values = []
        for cell in cells[1:]:
            m = _CREDITS.search(cell)
            if m:
                number = _usd(m.group(1).replace(" ", "").replace(",", "."))
                if number:
                    values.append(number)
        if values and cells[0] and not _CREDITS.search(cells[0]):
            out[cells[0].lower()] = str(min(values) * KIE_CREDIT_USD)
    return out


def kie_task_usd(data):
    """Actual USD of a completed Kie.ai task = credits consumed x $0.005 (recordInfo `data`); None when the response has no figure."""
    for source in (data, (data or {}).get("response") if isinstance(data, dict) else None):
        if isinstance(source, dict):
            for key in ("creditsConsumed", "consumeCredits", "credits"):
                value = _usd(source.get(key))
                if value is not None and not isinstance(source.get(key), bool):
                    return value * KIE_CREDIT_USD
    return None


# ------------------------------------------------------------------------------------------------ fetchers
async def _fetch_openrouter() -> dict:
    async with _session() as session:
        async with session.get(OPENROUTER_URL, proxy=proxy_url(), allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"OpenRouter HTTP {response.status}")
            data = parse_openrouter(json.loads(await response.text()))
    if not data:
        raise ValueError("OpenRouter returned nothing")
    return data


async def _fetch_fal(endpoints) -> dict:
    key = os.getenv("FAL_KEY", "").strip()
    endpoints = sorted({e for e in endpoints if e})
    if not key or not endpoints:
        return {}
    out = {}
    async with _session() as session:
        for i in range(0, len(endpoints), FAL_CHUNK):
            params = [("endpoint_id", e) for e in endpoints[i:i + FAL_CHUNK]]
            async with session.get(FAL_PRICING_URL, params=params, proxy=proxy_url(), headers={"Authorization": f"Key {key}"},
                                   allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError(f"fal.ai pricing HTTP {response.status}")
                out.update(parse_fal(json.loads(await response.text())))
    return out


async def _fetch_kie() -> dict:
    async with _session() as session:
        async with session.get(KIE_PRICING_URL, proxy=proxy_url(), allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"Kie.ai pricing HTTP {response.status}")
            return parse_kie_pricing(await response.text())


def fal_endpoints() -> list:
    import models_catalog as mc   # lazy: models_catalog imports this module
    return sorted({s.model for s in mc.CATALOG if s.provider == "fal" and s.kind != "voice"})


# ------------------------------------------------------------------------------------------------ snapshot
async def _load(key):
    try:
        redis = _client()
        if redis is not None:
            raw = await redis.get(key)
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
    except Exception:
        log.warning("redis unavailable for provider prices")
    return None


async def fetch_live_provider_prices(force=False) -> dict:
    """Snapshot of live tariffs. Fresh cache (6 h) -> live fetch (per provider; a failed provider keeps its last known values and
    is listed in `errors`) -> last saved snapshot. force=True skips the cache and re-reads the CBR rate too. Never raises."""
    if not force:
        cached = await _load(CACHE_KEY)
        if cached:
            _memory["snap"] = cached
            return cached
    last = await _load(LAST_KEY) or _memory["snap"] or {}
    errors = []
    snap = {"openrouter": last.get("openrouter") or {}, "fal": last.get("fal") or {}, "kie": last.get("kie") or {}}
    for name, call in (("openrouter", _fetch_openrouter), ("fal", lambda: _fetch_fal(fal_endpoints())), ("kie", _fetch_kie)):
        try:
            got = await call()
            if got or name == "fal":
                snap[name] = got or snap[name]
        except Exception as error:
            errors.append(f"{name}: {type(error).__name__}")
            log.warning("%s price fetch failed: %s", name, type(error).__name__)
    try:
        rate = await cbr_rate.refresh_usd_rub() if force else await cbr_rate.get_usd_rub()
    except Exception:
        rate = cbr_rate.last_known()
    snap.update(cbr_usd=str(rate), synced_at=int(time.time()), errors=errors)
    _memory["snap"] = snap
    try:
        redis = _client()
        if redis is not None:
            await redis.set(CACHE_KEY, json.dumps(snap), ex=CACHE_TTL)
            await redis.set(LAST_KEY, json.dumps(snap))
    except Exception:
        log.warning("redis unavailable for provider prices")
    return snap


# ------------------------------------------------------------------------------------------------ live USD per catalog slot
def live_flat_usd(spec, snap=None):
    """Live USD of ONE generation of `spec` from a snapshot (fal.ai unit price, OpenRouter image price, Kie.ai pricing page),
    else None. Per-second units are multiplied by the slot's duration."""
    snap = snap if snap is not None else _memory["snap"]
    if not snap:
        return None
    if spec.provider == "fal":
        row = (snap.get("fal") or {}).get(spec.model)
        price = _usd((row or {}).get("unit_price"))
        if price is None:
            return None
        unit = (row or {}).get("unit")
        if unit == "second" and spec.kind == "video":
            return price * spec.duration
        return price if unit in ("image", "video") else None
    if spec.provider == "suno":
        kie = snap.get("kie") or {}
        for name, usd in kie.items():
            if "suno" in name:
                return _usd(usd)
        return None
    if spec.kind == "image":
        return _usd(((snap.get("openrouter") or {}).get(spec.model) or {}).get("image")) or None
    return None


def live_text_rates(spec, snap=None):
    """(USD/prompt token, USD/completion token) of a text model from the snapshot, else None."""
    snap = snap if snap is not None else _memory["snap"]
    row = ((snap or {}).get("openrouter") or {}).get(spec.model)
    if not row or "prompt" not in row or "completion" not in row:
        return None
    return Decimal(row["prompt"]), Decimal(row["completion"])


def cached_override_usd(spec):
    """Used by models_catalog.quote for fal.ai / Suno slots: the live tariff from the in-process snapshot (None = unknown)."""
    try:
        return live_flat_usd(spec)
    except Exception:
        return None
