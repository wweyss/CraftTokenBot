"""Tokenomics V2.1: 10 credits = 1 RUB, category margins/minimums, live provider price reconciliation and the admin sync button.
No network, no paid calls: every provider and the CBR are mocked."""
import json
import os
import unittest
from decimal import Decimal
from unittest import mock

import cbr_rate
import database
import models_catalog as mc
import pricing
import provider_prices as pp
from test_admin_trends_refs import AdminTrendCase

ADMIN = {"ADMIN_IDS": "777"}
FAL = {"prices": [{"endpoint_id": "fal-ai/flux/dev", "unit_price": "0.05", "unit": "image", "currency": "USD"},
                  {"endpoint_id": "kling/v4/text-to-video", "unit_price": "0.2", "unit": "second", "currency": "USD"},
                  {"endpoint_id": "bad", "unit_price": "-1", "unit": "image", "currency": "USD"},
                  {"endpoint_id": "eur", "unit_price": "1", "unit": "image", "currency": "EUR"}]}
KIE_PAGE = ("<table><tr><th>Model</th><th>Price</th></tr><tr><td>Suno V5</td><td>12 credits / song</td></tr>"
            "<tr><td>Veo 3</td><td>40 credits (fast) 250 credits</td></tr><tr><td>Broken</td><td>n/a</td></tr></table>")


class MatrixTests(unittest.TestCase):
    def test_base_scale_and_category_minimums(self):
        self.assertEqual(pricing.NET_RUB_PER_CREDIT, Decimal("0.10"))
        self.assertEqual(pricing.CATEGORY_MIN, {"mass_text": 10, "flagship_text": 35})
        self.assertEqual(pricing.text_price("0", 85, "mass_text"), 10)
        self.assertEqual(pricing.text_price("0", 85, "flagship_text"), 35)
        self.assertEqual(pricing.calc_credits("0.01", 90, "0.68"), 36)

    def test_every_model_has_its_target_margin(self):
        expected = {"mass_text": ("haiku", "primary", "deepseek_flash", "qwen4_fast", "sonar_web"),
                    "flagship_text": ("sonnet55", "fable52", "opus55", "gpt4o", "astra", "sol62", "gemini4", "r1", "qwen4_max", "sonar_pro_web"),
                    "image": ("flux", "gemini_image", "seedream", "flux_dev", "flux31", "flux31_fast", "gpt_image26", "kling_image", "grok_image"),
                    "image_pro": ("banana3", "banana_pro", "seedream55", "gpt_image"),
                    "video": ("veo", "veo31_fast", "veo31", "wan", "wan3", "seedance", "seedance_flash", "hailuo", "kling_5", "kling4_5",
                              "runway45", "grok_video15", "grok_video_lite"),
                    "music": ("suno", "ace_step", "minimax_music"), "voice": ("voice_tts", "voice_clone")}
        for category, keys in expected.items():
            for key in keys:
                self.assertEqual(mc.ALL[key].category, category, key)
        self.assertEqual({c: float(m) for c, m in pricing.MARGINS.items()},
                         {"mass_text": .78, "flagship_text": .68, "image": .63, "image_pro": .68, "video": .48, "music": .68, "voice": .68})
        for key in expected["video"]:
            self.assertTrue(mc.ALL[key].paid_only, key)

    def test_nano_banana_pro_never_sells_below_documented_provider_cost(self):
        spec = mc.ALL["banana_pro"]
        self.assertEqual((spec.fallback_usd, spec.reserve_usd), (Decimal("0.134"), Decimal("0.134")))
        self.assertFalse(mc.ALL["gemini4"].bonus_ok)
        self.assertTrue(mc.ALL["gemini4"].paid_only)

    def test_image_fallback_prices_land_in_the_target_corridors(self):
        for key in ("flux", "seedream", "gemini_image", "flux_dev", "flux31", "gpt_image26", "kling_image"):
            spec = mc.ALL[key]
            self.assertTrue(75 <= pricing.fixed_price(spec.fallback_usd, 85, spec.category) <= 110, key)
        for key in ("banana3", "gpt_image", "seedream55"):
            spec = mc.ALL[key]
            self.assertTrue(100 <= pricing.fixed_price(spec.fallback_usd, 85, spec.category) <= 200, key)

    def test_welcome_bonus_and_packages(self):
        from payments import PACKAGES
        self.assertEqual(database.WELCOME_BONUS, 250)
        self.assertEqual([(p.credits, p.rub, p.stars) for p in PACKAGES.values()],
                         [(1000, 100, 85), (2600, 250, 210), (5300, 500, 420), (11000, 1000, 840), (28500, 2500, 2090)])


class ParserTests(unittest.TestCase):
    def test_openrouter_keeps_prompt_completion_image(self):
        out = pp.parse_openrouter({"data": [{"id": "a/b", "pricing": {"prompt": "0.000001", "completion": "0.000002", "image": "0.04", "request": "1"}}, {"nope": 1}]})
        self.assertEqual(out, {"a/b": {"prompt": "0.000001", "completion": "0.000002", "image": "0.04"}})

    def test_fal_rows_need_usd_and_a_sane_price(self):
        self.assertEqual(pp.parse_fal(FAL), {"fal-ai/flux/dev": {"unit_price": "0.05", "unit": "image"},
                                             "kling/v4/text-to-video": {"unit_price": "0.2", "unit": "second"}})

    def test_kie_pricing_page_and_task_credits(self):
        out = pp.parse_kie_pricing(KIE_PAGE)
        self.assertEqual({k: Decimal(v) for k, v in out.items()}, {"suno v5": Decimal("0.060"), "veo 3": Decimal("0.200")})  # cheapest SKU x $0.005
        self.assertEqual(pp.kie_task_usd({"creditsConsumed": 20}), Decimal("0.100"))
        self.assertIsNone(pp.kie_task_usd({"state": "success"}))
        self.assertIsNone(pp.kie_task_usd(None))

    def test_live_usd_per_slot(self):
        snap = {"fal": pp.parse_fal(FAL), "kie": {"suno v5": "0.06"}, "openrouter": {"openai/gpt-image-2": {"image": "0.07"}}}
        self.assertEqual(pp.live_flat_usd(mc.ALL["flux_dev"], snap), Decimal("0.05"))
        self.assertEqual(pp.live_flat_usd(mc.ALL["kling4_5"], snap), Decimal("1.0"))     # $0.2 per second x 5 s
        self.assertEqual(pp.live_flat_usd(mc.ALL["suno"], snap), Decimal("0.06"))
        self.assertEqual(pp.live_flat_usd(mc.ALL["gpt_image"], snap), Decimal("0.07"))
        self.assertIsNone(pp.live_flat_usd(mc.ALL["flux31"], snap))


class SnapshotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pp._memory["snap"] = None
        for patcher in (mock.patch.object(pp, "_client", return_value=None), mock.patch.dict(os.environ, {"FAL_KEY": "k"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_snapshot_collects_all_providers_and_cbr(self):
        with mock.patch.object(pp, "_fetch_openrouter", mock.AsyncMock(return_value={"a/b": {"prompt": "1"}})), \
             mock.patch.object(pp, "_fetch_fal", mock.AsyncMock(return_value={"x": {"unit_price": "1", "unit": "image"}})), \
             mock.patch.object(pp, "_fetch_kie", mock.AsyncMock(return_value={"suno": "0.06"})), \
             mock.patch.object(cbr_rate, "refresh_usd_rub", mock.AsyncMock(return_value=Decimal("91.5"))):
            snap = await pp.fetch_live_provider_prices(force=True)
        self.assertEqual((snap["cbr_usd"], snap["errors"], sorted(snap["kie"])), ("91.5", [], ["suno"]))
        self.assertTrue(snap["synced_at"] > 0)

    async def test_failed_provider_keeps_last_known_values(self):
        pp._memory["snap"] = {"openrouter": {"old": {}}, "fal": {"old": {}}, "kie": {"old": "1"}}
        with mock.patch.object(pp, "_fetch_openrouter", mock.AsyncMock(side_effect=OSError)), \
             mock.patch.object(pp, "_fetch_fal", mock.AsyncMock(return_value={})), \
             mock.patch.object(pp, "_fetch_kie", mock.AsyncMock(side_effect=ValueError)), \
             mock.patch.object(cbr_rate, "refresh_usd_rub", mock.AsyncMock(return_value=Decimal("90"))):
            snap = await pp.fetch_live_provider_prices(force=True)
        self.assertEqual((snap["openrouter"], snap["kie"], snap["fal"]), ({"old": {}}, {"old": "1"}, {"old": {}}))
        self.assertEqual(snap["errors"], ["openrouter: OSError", "kie: ValueError"])

    async def test_fal_requests_are_chunked_by_50_and_keyed(self):
        calls = []

        class Resp:
            status = 200

            async def text(self):
                return json.dumps({"prices": []})

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class Sess:
            def get(self, url, params=None, headers=None, **kw):
                calls.append((url, len(params), headers))
                return Resp()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False
        with mock.patch.object(pp, "_session", return_value=Sess()):
            await pp._fetch_fal([f"fal-ai/m{i}" for i in range(120)])
        self.assertEqual([c[1] for c in calls], [50, 50, 20])
        self.assertTrue(all(c[0] == pp.FAL_PRICING_URL and c[2] == {"Authorization": "Key k"} for c in calls))

    async def test_live_fal_tariff_moves_the_catalog_price_up_and_down(self):
        spec = mc.ALL["flux_dev"]
        with mock.patch.dict(os.environ, {"FAL_KEY": "k"}):
            pp._memory["snap"] = {"fal": {spec.model: {"unit_price": "0.01", "unit": "image"}}}
            low = await mc.quote(spec, {}, Decimal(90), {})
            pp._memory["snap"] = {"fal": {spec.model: {"unit_price": "0.09", "unit": "image"}}}
            high = await mc.quote(spec, {}, Decimal(90), {})
        self.assertEqual(low.api_usd, Decimal("0.01"))   # a cheaper live tariff lowers the price too
        self.assertEqual(high.api_usd, Decimal("0.09"))
        self.assertGreater(high.credits, low.credits)


class AdminPricingTests(AdminTrendCase):
    SNAP = {"cbr_usd": "90", "synced_at": 1765000000, "errors": [], "fal": {"fal-ai/flux/dev": {"unit_price": "0.09", "unit": "image"}},
            "openrouter": {}, "kie": {}}

    async def test_admin_only_and_csrf_checked(self):
        with mock.patch.dict(os.environ, ADMIN):
            self.db.tg[self.uid] = 5
            self.assertEqual((await self.client.get("/api/admin/pricing")).status, 404)
            self.assertEqual((await self.client.post("/api/admin/pricing/sync", json={}, headers=await self.hdr_csrf())).status, 404)
            self.db.tg[self.uid] = 777
            self.assertEqual((await self.client.post("/api/admin/pricing/sync", json={}, headers=self.hdr())).status, 403)  # no CSRF token

    async def test_sync_recalculates_and_flags_price_drift(self):
        fetch = mock.AsyncMock(return_value=self.SNAP)
        with mock.patch.dict(os.environ, ADMIN), mock.patch.object(pp, "fetch_live_provider_prices", fetch), \
             mock.patch("web_admin.openrouter_pricing.get_catalog", mock.AsyncMock(return_value={})), \
             mock.patch("web_admin.openrouter_pricing.get_media_catalog", mock.AsyncMock(return_value={})):
            self.db.tg[self.uid] = 777
            r = await self.client.post("/api/admin/pricing/sync", json={}, headers=await self.hdr_csrf())
            body = await r.json()
        self.assertEqual(r.status, 200)
        fetch.assert_awaited_once_with(force=True)
        self.assertEqual((body["cbr_usd"], body["credit_rub"], body["synced_at"]), (90.0, 0.1, 1765000000))
        row = next(x for x in body["rows"] if x["key"] == "flux_dev")
        self.assertEqual((row["db_usd"], row["live_usd"]), (0.03, 0.09))
        self.assertGreater(row["live_credits"], row["db_credits"])
        self.assertTrue(row["drift"] and row["drift_pct"] > 100)
        flat = next(x for x in body["rows"] if x["key"] == "flux31")
        self.assertEqual((flat["live_usd"], flat["drift"]), (None, False))


if __name__ == "__main__":
    unittest.main()
