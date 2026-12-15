"""Daily price of the web prompt enhancer ("fast" / "creative"), derived from the OpenRouter tariffs.

Once per 24 h (and at start-up when the stored cache is older) the tariffs are fetched, converted to whole credits with
the project's single margin formula (pricing.py) and stored in PostgreSQL, so users see a stable price all day.
Fail-safe: an unavailable OpenRouter or a missing/zero tariff keeps the previous valid cache, else the static fallback.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import models_catalog as mc
import openrouter_pricing
from pricing import text_price, tokens_cost_usd

MODES = {"fast": "deepseek_flash", "creative": "claude"}   # mode -> text model key (same as main.WEB_ENHANCE_MODELS)
STATIC_FALLBACK = {"fast": 1, "creative": 4}        # last resort when there is neither cache nor a usable tariff
TTL = timedelta(hours=24)
PROMPT_TOKENS = 300      # a short idea plus the system instruction
COMPLETION_TOKENS = 250  # a rewritten prompt of 2-4 sentences


def compute(catalog, cbr):
    """[(mode, model, prompt_usd, completion_usd, credits)] for the modes with a valid positive live tariff."""
    rows = []
    for mode, key in MODES.items():
        spec = mc.TEXT_BY_KEY[key]
        rates = openrouter_pricing.token_rates(catalog, spec.model)
        if rates is None or rates[0] <= 0 or rates[1] <= 0:
            continue
        usd = tokens_cost_usd(rates, PROMPT_TOKENS, COMPLETION_TOKENS)
        rows.append((mode, spec.model, rates[0], rates[1], text_price(usd, cbr, spec.category)))
    return rows


def fallback_credits(cbr):
    """Credits from the catalog's static fallback rates (USD per 1M tokens)."""
    out = {}
    for mode, key in MODES.items():
        spec = mc.TEXT_BY_KEY[key]
        try:
            rates = tuple(Decimal(str(x)) / 1_000_000 for x in spec.fallback_rates)
            out[mode] = text_price(tokens_cost_usd(rates, PROMPT_TOKENS, COMPLETION_TOKENS), cbr, spec.category)
        except Exception:
            out[mode] = STATIC_FALLBACK[mode]
    return out


class EnhancePricing:
    def __init__(self, db, fetch=None, get_cbr=None, now=None):
        self.db = db
        self._fetch = fetch or openrouter_pricing._fetch
        self._get_cbr = get_cbr
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.cache = {}
        self.fallback = dict(STATIC_FALLBACK)

    def credits(self, mode):
        row = self.cache.get(mode)
        return row["credits"] if row else self.fallback.get(mode, STATIC_FALLBACK[mode])

    def prices(self):
        return {mode: self.credits(mode) for mode in MODES}

    def stale(self):
        return any(m not in self.cache or self._now() - self.cache[m]["synced_at"] >= TTL for m in MODES)

    async def _cbr(self):
        if self._get_cbr is None:
            from cbr_rate import get_usd_rub
            self._get_cbr = get_usd_rub
        return await self._get_cbr()

    async def sync(self):
        """Fetch + store new prices. Never raises; returns True when a fresh valid cache was saved."""
        log = logging.getLogger(__name__)
        try:
            catalog = await self._fetch()
            rows = compute(catalog, await self._cbr())
            if len(rows) != len(MODES):
                raise ValueError("missing or zero OpenRouter tariff")
            await self.db.save_price_cache(rows)
            self.cache = await self.db.load_price_cache()
            return True
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("OpenRouter price sync failed (%s); keeping the previous prices", type(error).__name__)
            return False

    async def start(self):
        """Load the stored cache and the fallback; sync right away only if the cache is missing or older than 24 h."""
        log = logging.getLogger(__name__)
        try:
            self.cache = await self.db.load_price_cache()
        except Exception:
            log.warning("price cache unavailable", exc_info=True)
        try:
            self.fallback = fallback_credits(await self._cbr())
        except Exception:
            log.warning("fallback enhance prices unavailable; using static values")
        if self.stale():
            await self.sync()

    async def run(self, interval=3600):
        """Hourly check; a real fetch happens only when the cache is older than 24 h, so prices change at most daily."""
        while True:
            await asyncio.sleep(interval)
            if self.stale():
                await self.sync()
