"""POST /api/prompts/enhance (auth, CSRF, moderation, 1-credit billing, fast/creative), history kind filter, migration 0013."""
import re
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock

import database
import enhance_pricing
import models_catalog as mc
import openrouter_pricing as orp
from enhance_pricing import EnhancePricing
from pricing import text_price
from test_sprint6 import ORIGIN, FakeDB, PlatformCase, ROOT


class Res:
    def __init__(self, total):
        self.total = total


class BillingDB(FakeDB):
    def __init__(self):
        super().__init__()
        self.balance, self.calls, self.kinds = 5, [], []

    async def reserve_credits(self, uid, amount, reason, *, paid_only=False, budget=None):
        self.calls.append(("reserve", amount))
        if self.balance < amount:
            return None
        self.balance -= amount
        return Res(amount)

    async def capture_credits(self, uid, reservation, final, reason, **kw):
        self.calls.append(("capture", final, kw.get("model")))
        return final

    async def refund_credits(self, uid, reservation, reason):
        self.balance += reservation.total
        self.calls.append(("refund", reservation.total))

    async def list_generations(self, uid, limit=20, cursor=None, kind=None):
        self.kinds.append(kind)
        return [], False


class EnhanceCase(PlatformCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = BillingDB
        self.db.balance, self.db.calls, self.db.kinds = 5, [], []
        self.seen = []

        async def enhancer(mode, kind, prompt):
            self.seen.append((mode, kind, prompt))
            return f"Улучшено[{mode}/{kind}]: {prompt}", "0.0004", False, "deepseek/deepseek-chat"
        self.platform.enhancer = enhancer

    async def post(self, body, *, csrf=True, origin=True):
        headers = dict(ORIGIN) if origin else {}
        if csrf:
            headers["X-CSRF-Token"] = await self.csrf()
        return await self.client.post("/api/prompts/enhance", json=body, headers=headers)

    GOOD = {"prompt": "кот на крыше", "mode": "fast", "kind": "image"}

    async def test_requires_login(self):
        r = await self.client.post("/api/prompts/enhance", json=self.GOOD, headers=ORIGIN)
        self.assertEqual(r.status, 401)
        self.assertEqual(self.db.calls, [])

    async def test_requires_csrf_and_origin(self):
        await self.login()
        self.assertEqual((await self.post(self.GOOD, csrf=False)).status, 403)
        self.assertEqual((await self.post(self.GOOD, origin=False)).status, 403)
        self.assertEqual(self.db.calls, [])
        self.assertEqual(self.seen, [])

    async def test_moderation_blocks_before_any_charge(self):
        await self.login()
        with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=False)):
            r = await self.post(self.GOOD)
        self.assertEqual(r.status, 422)
        self.assertEqual((self.db.calls, self.seen), ([], []))

    async def test_fast_and_creative_charge_one_credit(self):
        await self.login()
        for mode, kind in (("fast", "image"), ("creative", "video")):
            with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
                r = await self.post({"prompt": "кот", "mode": mode, "kind": kind})
            body = await r.json()
            self.assertEqual((r.status, body["ok"], body["credits"]), (200, True, 1))
            self.assertIn(f"{mode}/{kind}", body["prompt"])
        self.assertEqual([c[:2] for c in self.db.calls], [("reserve", 1), ("capture", 1)] * 2)
        self.assertEqual(self.db.balance, 3)
        self.assertEqual([s[:2] for s in self.seen], [("fast", "image"), ("creative", "video")])

    async def test_invalid_input_rejected_without_charge(self):
        await self.login()
        for bad in ({"prompt": "", "mode": "fast", "kind": "image"}, {"prompt": "x" * 4001, "mode": "fast", "kind": "image"},
                    {"prompt": "x", "mode": "turbo", "kind": "image"}, {"prompt": "x", "mode": "fast", "kind": "chat"},
                    {"prompt": 5, "mode": "fast", "kind": "image"}, [1]):
            self.assertEqual((await self.post(bad)).status, 400)
        self.assertEqual(self.db.calls, [])

    async def test_insufficient_funds(self):
        await self.login()
        self.db.balance = 0
        with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
            r = await self.post(self.GOOD)
        self.assertEqual(r.status, 402)
        self.assertEqual(self.seen, [])

    async def test_provider_failure_refunds(self):
        await self.login()

        async def boom(mode, kind, prompt):
            raise RuntimeError("provider down: secret-detail")
        self.platform.enhancer = boom
        with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
            r = await self.post(self.GOOD)
        body = await r.json()
        self.assertEqual(r.status, 502)
        self.assertNotIn("secret", str(body))
        self.assertEqual(self.db.balance, 5)
        self.assertEqual([c[0] for c in self.db.calls], ["reserve", "refund"])

    async def test_modes_are_priced_separately_and_creative_is_paid_only(self):
        await self.login()
        self.platform.enhance_prices = lambda: {"fast": 1, "creative": 4}
        flags = []
        original = self.db.reserve_credits

        async def spy(uid, amount, reason, *, paid_only=False, budget=None):
            flags.append(paid_only)
            return await original(uid, amount, reason, paid_only=paid_only)
        self.db.reserve_credits = spy
        for mode, price in (("fast", 1), ("creative", 4)):
            with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
                body = await (await self.post({"prompt": "кот", "mode": mode, "kind": "image"})).json()
            self.assertEqual((body["ok"], body["credits"]), (True, price))
        self.assertEqual([c[:2] for c in self.db.calls], [("reserve", 1), ("capture", 1), ("reserve", 4), ("capture", 4)])
        self.assertEqual(flags, [False, True])
        me = await (await self.client.get("/api/auth/me")).json()
        self.assertEqual(me["enhance_prices"], {"fast": 1, "creative": 4})

    async def test_broken_price_source_falls_back_to_one_credit(self):
        self.platform.enhance_prices = lambda: {"fast": 0, "creative": "x"}
        self.assertEqual(self.platform.enhance_price_map(), {"fast": 1, "creative": 1})


class FakePriceDB:
    def __init__(self, rows=None):
        self.rows, self.saved = rows or {}, 0

    async def load_price_cache(self):
        return dict(self.rows)

    async def save_price_cache(self, rows):
        self.saved += 1
        now = datetime.now(timezone.utc)
        self.rows = {m: {"model": mod, "prompt_usd": p, "completion_usd": c, "credits": cr, "synced_at": now}
                     for m, mod, p, c, cr in rows}


CATALOG = {"deepseek/deepseek-v4.1-flash-1214": {"prompt": "0.00000015", "completion": "0.0000006"},
           "deepseek/deepseek-chat": {"prompt": "0.0000003", "completion": "0.0000012"},
           "anthropic/claude-sonnet-5.5": {"prompt": "0.000002", "completion": "0.00001"}}


def pricing_for(db, catalog, *, now=None):
    async def fetch():
        if isinstance(catalog, Exception):
            raise catalog
        return catalog
    async def cbr():
        return Decimal("90")
    return EnhancePricing(db, fetch=fetch, get_cbr=cbr, now=now)


class DailyPriceCache(unittest.IsolatedAsyncioTestCase):
    async def test_sync_prices_modes_separately_with_the_project_formula(self):
        db = FakePriceDB()
        pricing = pricing_for(db, CATALOG)
        await pricing.start()
        self.assertEqual(pricing.prices(), {"fast": 1, "creative": 3})
        self.assertEqual(db.saved, 1)

    async def test_fresh_cache_is_not_refetched_before_24h(self):
        db = FakePriceDB()
        await pricing_for(db, CATALOG).start()
        again = pricing_for(db, ConnectionError("must not be called"))
        await again.start()
        self.assertEqual((db.saved, again.prices()), (1, {"fast": 1, "creative": 3}))
        self.assertFalse(again.stale())
        later = pricing_for(db, CATALOG, now=lambda: datetime.now(timezone.utc) + timedelta(hours=25))
        await later.start()
        self.assertEqual(db.saved, 2)

    async def test_network_error_keeps_previous_valid_cache(self):
        old = datetime.now(timezone.utc) - timedelta(hours=30)
        db = FakePriceDB({m: {"model": "x", "prompt_usd": 1, "completion_usd": 1, "credits": c, "synced_at": old}
                          for m, c in (("fast", 2), ("creative", 7))})
        pricing = pricing_for(db, ConnectionError("down"))
        await pricing.start()
        self.assertEqual((pricing.prices(), db.saved), ({"fast": 2, "creative": 7}, 0))

    async def test_zero_or_missing_tariff_is_rejected(self):
        for bad in ({**CATALOG, "anthropic/claude-sonnet-5.5": {"prompt": "0", "completion": "0.00001"}},
                    {"deepseek/deepseek-chat": CATALOG["deepseek/deepseek-chat"]}, {}):
            db = FakePriceDB()
            pricing = pricing_for(db, bad)
            await pricing.start()
            self.assertEqual(db.saved, 0)
            self.assertGreaterEqual(min(pricing.prices().values()), 1)   # static/fallback prices, never zero

    async def test_no_cache_and_no_network_uses_catalog_fallback(self):
        pricing = pricing_for(FakePriceDB(), ConnectionError("down"))
        await pricing.start()
        self.assertEqual(pricing.prices(), {"fast": 1, "creative": 3})   # catalog fallback rates of DeepSeek Flash / Sonnet 5.5


class CheapestFastModel(unittest.IsolatedAsyncioTestCase):
    """«Быстро» takes the cheapest fast model of the fetched OpenRouter list (not a fixed one); «Креативно» is Claude Sonnet 5.5."""

    FAST = {"deepseek/deepseek-v4.1-flash-1214": {"prompt": "0.000000018", "completion": "0.0000003"},
            "deepseek/deepseek-chat": {"prompt": "0.00000032", "completion": "0.00000089"},
            "anthropic/claude-haiku-5.5": {"prompt": "0.0000001", "completion": "0.0000005"},
            "google/gemini-2.5-flash-lite": {"prompt": "0.0000001", "completion": "0.0000004"},
            "openai/gpt-4o-mini": {"prompt": "0.00000015", "completion": "0.0000006"},
            "anthropic/claude-sonnet-5.5": {"prompt": "0.000002", "completion": "0.00001"}}

    def test_candidates_are_real_fast_models_and_creative_is_the_current_sonnet(self):
        self.assertEqual(enhance_pricing.MODES["creative"], "sonnet55")
        self.assertEqual(mc.TEXT_BY_KEY["sonnet55"].model, "anthropic/claude-sonnet-5.5")
        families = {slug.split("/")[1].split("-")[0] for slug in enhance_pricing.FAST_CANDIDATES}
        self.assertTrue({"deepseek", "claude", "gemini", "gpt"} <= families)
        self.assertEqual(enhance_pricing.FAST_CANDIDATES[0], mc.TEXT_BY_KEY[enhance_pricing.MODES["fast"]].model)   # offline default

    def test_cheapest_candidate_wins_by_the_live_tariff(self):
        slug, rates = enhance_pricing.cheapest_fast(orp.parse_models({"data": [{"id": k, "pricing": v} for k, v in self.FAST.items()]}))
        self.assertEqual(slug, "deepseek/deepseek-v4.1-flash-1214")
        cheaper = {**self.FAST, "google/gemini-2.5-flash-lite": {"prompt": "0.000000001", "completion": "0.000000002"}}
        slug, _ = enhance_pricing.cheapest_fast(orp.parse_models({"data": [{"id": k, "pricing": v} for k, v in cheaper.items()]}))
        self.assertEqual(slug, "google/gemini-2.5-flash-lite")      # the winner follows the prices, nothing is hard-wired

    def test_missing_or_zero_tariffs_are_skipped_and_none_means_no_choice(self):
        zero = {**self.FAST, "deepseek/deepseek-v4.1-flash-1214": {"prompt": "0", "completion": "0.0000003"}}
        slug, _ = enhance_pricing.cheapest_fast(orp.parse_models({"data": [{"id": k, "pricing": v} for k, v in zero.items()]}))
        self.assertEqual(slug, "google/gemini-2.5-flash-lite")   # a zero tariff is never "cheapest"
        self.assertIsNone(enhance_pricing.cheapest_fast(orp.parse_models({"data": [{"id": "x/y", "pricing": {"prompt": "1", "completion": "1"}}]})))
        self.assertIsNone(enhance_pricing.cheapest_fast({}))

    async def test_sync_stores_the_picked_model_and_prices_come_from_the_margin_formula(self):
        db = FakePriceDB()
        pricing = pricing_for(db, orp.parse_models({"data": [{"id": k, "pricing": v} for k, v in self.FAST.items()]}))
        await pricing.start()
        self.assertEqual(pricing.model("fast"), "deepseek/deepseek-v4.1-flash-1214")
        self.assertEqual(pricing.model("creative"), "anthropic/claude-sonnet-5.5")
        fast_usd = Decimal("0.000000018") * 300 + Decimal("0.0000003") * 250
        creative_usd = Decimal("0.000002") * 300 + Decimal("0.00001") * 250
        self.assertEqual(pricing.prices(), {"fast": text_price(fast_usd, Decimal(90), "mass_text"),
                                            "creative": text_price(creative_usd, Decimal(90), "flagship_text")})
        # a new daily tariff moves the pick and the price
        pricing2 = pricing_for(FakePriceDB(), orp.parse_models({"data": [{"id": k, "pricing": v} for k, v in {
            **self.FAST, "deepseek/deepseek-v4.1-flash-1214": {"prompt": "0.000005", "completion": "0.00002"},
            "anthropic/claude-sonnet-5.5": {"prompt": "0.00001", "completion": "0.00005"}}.items()]}))
        await pricing2.start()
        self.assertEqual(pricing2.model("fast"), "google/gemini-2.5-flash-lite")
        self.assertGreater(pricing2.prices()["creative"], pricing.prices()["creative"])

    def test_no_cache_model_is_the_catalog_default(self):
        pricing = EnhancePricing(FakePriceDB())
        self.assertEqual((pricing.model("fast"), pricing.model("creative")),
                         ("deepseek/deepseek-v4.1-flash-1214", "anthropic/claude-sonnet-5.5"))


class HistoryKind(PlatformCase):
    async def test_kind_filter_is_validated_and_passed(self):
        self.db.__class__ = BillingDB
        self.db.balance, self.db.calls, self.db.kinds = 0, [], []
        await self.login()
        self.assertEqual((await self.client.get("/api/miniapp/history?kind=image")).status, 200)
        self.assertEqual((await self.client.get("/api/miniapp/history?kind=bogus")).status, 400)
        self.assertEqual(self.db.kinds, ["image"])


class Migration0013(unittest.TestCase):
    def test_grants_are_minimal_and_guarded(self):
        text = (ROOT / "migrations/versions/0013_grant_hidden_at_privileges.py").read_text(encoding="utf-8")
        self.assertIn('down_revision = "0012_history_retention"', text)
        self.assertIn("IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app')", text)
        self.assertIn("GRANT SELECT, INSERT, UPDATE ON dialogs TO gptstudio_app;", text)
        self.assertIn("GRANT UPDATE (hidden_at) ON generation_jobs TO gptstudio_app;", text)
        self.assertNotRegex(text, r"(?i)\bDELETE\b|\bTRUNCATE\b|DROP\s|ALL PRIVILEGES")
        self.assertEqual(re.search(r'^revision = "([^"]+)"', text, re.M).group(1), "0013_grant_hidden_at_privileges")


if __name__ == "__main__":
    unittest.main()
