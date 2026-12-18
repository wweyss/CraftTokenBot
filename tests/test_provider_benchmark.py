"""3-provider USD comparison: fal unit scaling, Kie per-second rows, OpenRouter family matching, admin fields (no network)."""
import os
import unittest
from decimal import Decimal
from unittest import mock

import models_catalog as mc
import provider_prices as pp
from web_admin import AdminMixin

SPEC = {s.key: s for s in mc.CATALOG}


class BenchmarkTests(unittest.TestCase):
    def test_fal_second_unit_scales_to_slot_duration(self):
        snap = {"fal": {"fal-ai/kling-video/v2.1/standard": {"unit_price": "0.05", "unit": "second"}}}
        self.assertEqual(pp.benchmark(SPEC["kling_5"], snap)["fal_usd"], Decimal("0.25"))
        self.assertEqual(pp.benchmark(SPEC["kling_10"], snap)["fal_usd"], Decimal("0.50"))

    def test_10s_scales_to_twice_5s_on_fal_and_kie(self):
        snap = {"fal": {"fal-ai/kling-video/v2.1/standard": {"unit_price": "0.05", "unit": "second"}}, "kie": {"kling 2.1": "0.2525"}}
        five, ten = pp.benchmark(SPEC["kling_5"], snap), pp.benchmark(SPEC["kling_10"], snap)
        self.assertEqual(ten["fal_usd"], five["fal_usd"] * 2)
        self.assertEqual(five["kie_usd"], Decimal("0.2525"))
        self.assertEqual(ten["kie_usd"], Decimal("0.5050"))
        with mock.patch.dict(os.environ, {"KIE_API_KEY": "k", "KIE_MEDIA_MODELS": '{"kling_5": "kling/v2-1-standard", "kling_10": "kling/v2-1-standard"}'}):
            self.assertEqual(pp.live_match(SPEC["kling_10"], snap, "kie")["usd"], Decimal("0.5050"))
            self.assertEqual(pp.live_match(SPEC["kling_5"], snap, "kie")["usd"], Decimal("0.2525"))

    def test_fal_voice_scaled_to_1000_chars(self):
        row = {"unit_price": "0.00003", "unit": "character"}
        self.assertEqual(pp._fal_scaled(SPEC["voice_tts"], row), Decimal("0.03"))
        self.assertEqual(pp._fal_scaled(SPEC["voice_tts"], {"unit_price": "0.30", "unit": "1000 characters"}), Decimal("0.30"))
        self.assertIsNone(pp._fal_scaled(SPEC["voice_tts"], {"unit_price": "1", "unit": "megapixel"}))

    def test_kie_per_second_page_and_scaling(self):
        page = "<table><tr><td>Kling 2.1</td><td>$0.04 / s</td></tr><tr><td>Header</td><td>x</td></tr></table>"
        self.assertEqual(pp.parse_kie_per_second(page), {"kling 2.1": "0.04"})
        snap = {"kie_second": {"kling 2.1": "0.04"}, "kie": {}}
        self.assertEqual(pp.benchmark(SPEC["kling_10"], snap)["kie_usd"], Decimal("0.40"))

    def test_missing_providers_are_none(self):
        self.assertEqual(pp.benchmark(SPEC["kling_5"], {"openrouter": {}, "fal": {}, "kie": {}}),
                         {"openrouter_usd": None, "fal_usd": None, "kie_usd": None})

    def test_qwen_max_alias_and_seedance_family(self):
        table = {"qwen/qwen3-max": {"prompt": "0.000001", "completion": "0.000004"}, "bytedance/seedance-2.5-flash": {"second": "0.07"},
                 "bytedance/seedance-2.5-pro": {"second": "0.1"}}
        self.assertEqual(pp.openrouter_row(table, "qwen/qwen-max")[0], "qwen/qwen3-max")
        siblings = {s.model for s in mc.CATALOG}
        # the -flash twin is another catalog model and never stands in for Seedance 2.5
        self.assertEqual(pp.openrouter_family_row(table, "bytedance/seedance-2.5", siblings)[0], "bytedance/seedance-2.5-pro")
        self.assertEqual(pp.openrouter_family_row(table, "bytedance/seedance-2.5-flash", siblings)[0], "bytedance/seedance-2.5-flash")

    def test_admin_savings_vs_active_provider(self):
        snap = {"fal": {"fal-ai/kling-video/v2.1/standard": {"unit_price": "0.05", "unit": "second"}},
                "kie_second": {"kling 2.1": "0.03"}, "kie": {}}
        got = AdminMixin.compare_fields(SPEC["kling_5"], snap, "fal", None)
        self.assertEqual((got["cheapest"], got["fal_usd"], got["kie_usd"], got["openrouter_usd"]), ("kie", 0.25, 0.15, None))
        self.assertEqual(got["savings_pct"], 40.0)
        got = AdminMixin.compare_fields(SPEC["kling_5"], {"fal": snap["fal"]}, "fal", None)
        self.assertEqual((got["cheapest"], got["savings_pct"]), ("fal", None))

    def test_fal_endpoints_include_benchmark_ids(self):
        with mock.patch.dict(pp.BENCHMARK_OVERRIDES, {"gpt_image": {"fal_id": "fal-ai/x/test"}}):
            self.assertIn("fal-ai/x/test", pp.fal_endpoints())


if __name__ == "__main__":
    unittest.main()


class VideoTierAndSwitchTests(unittest.TestCase):
    SKUS = {"duration_seconds_480p": "0.05", "duration_seconds_720p": "0.10", "duration_seconds_1080p": "0.20"}

    def test_openrouter_video_uses_own_resolution_tier(self):
        row = {"skus": self.SKUS}
        wan, wan3 = SPEC["wan"], SPEC["wan3"]
        self.assertEqual(wan.res_label, "480p")
        self.assertEqual(pp.openrouter_video_tier_usd(row, wan), Decimal("0.25"))   # 480p x 5 s, never the 1080p $1.00
        self.assertEqual(pp.openrouter_video_tier_usd(row, SPEC["veo"]), Decimal("0.40"))   # 720p x 4 s
        self.assertEqual(SPEC["kling_5"].res_label, "720p")
        snap = {"openrouter": {"alibaba/wan-3.0": row}}
        self.assertEqual(pp.benchmark(wan3, snap)["openrouter_usd"], Decimal("0.25"))
        self.assertEqual(pp.live_match(wan3, snap)["usd"], Decimal("0.25"))

    def test_parse_openrouter_videos_keeps_tiers(self):
        out = pp.parse_openrouter_videos({"data": [{"id": "a/b", "pricing_skus": self.SKUS}]})
        self.assertEqual(out["a/b"]["skus"], self.SKUS)

    def test_kie_rows_of_other_tiers_are_ignored(self):
        kie = {"seedance 2.5 1080p": "1.00", "seedance 2.5 720p": "0.52", "seedance 2.5 480p 5s": "0.30"}
        self.assertEqual(pp.kie_row(SPEC["seedance"], kie)[1], Decimal("0.30"))
        self.assertEqual(pp.kie_row(SPEC["seedance_10"], {"seedance 2.5 480p 5s": "0.30"})[1], None)

    def test_fal_chunk_isolates_a_bad_endpoint(self):
        import asyncio, json as _json

        class Resp:
            def __init__(self, status, body): self.status, self._b = status, body
            async def text(self): return self._b
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False

        class Sess:
            def get(self, url, params=None, **kw):
                ids = [v for k, v in params if k == "endpoint_id"]
                if "bad" in ids:
                    return Resp(400, "{}")
                return Resp(200, _json.dumps({"prices": [{"endpoint_id": i, "unit_price": 0.1, "unit": "image", "currency": "USD"} for i in ids]}))
        out = {}
        asyncio.run(pp._fal_chunk(Sess(), "k", ["a", "bad", "c"], out))
        self.assertEqual(sorted(out), ["a", "c"])

    def test_provider_override_and_availability(self):
        spec = SPEC["kling_5"]
        pp.set_overrides({})
        with mock.patch.dict(os.environ, {"FAL_KEY": "x", "KIE_API_KEY": "k", "KIE_MEDIA_MODELS": '{"kling_5": "kling/v2-1-standard"}'}):
            self.assertEqual(pp.available_providers(spec), ["fal", "kie"])
            self.assertEqual(pp.primary_provider(spec), "kie")   # the env route is the default
            pp.set_overrides({"kling_5": "fal"})
            self.assertEqual(pp.primary_provider(spec), "fal")
        with mock.patch.dict(os.environ, {"FAL_KEY": "x", "KIE_API_KEY": "", "SUNO_API_KEY": "", "KIE_MEDIA_MODELS": ""}):
            pp.set_overrides({"kling_5": "kie"})
            self.assertEqual(pp.primary_provider(spec), "fal")   # an override of an unavailable provider is ignored
        pp.set_overrides({})

    def test_pinned_provider_goes_first(self):
        import provider_routing as pr
        self.assertEqual(pr.order("k", ["openrouter", "kie"], "openrouter", pinned="kie"), ["kie", "openrouter"])
        self.assertEqual(pr.order("k", ["openrouter", "kie"], "openrouter"), ["openrouter", "kie"])


class ActualBillingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from web_jobs import WebJobs
        self.actual = WebJobs.actual_credits

    async def quote(self, key):
        return await mc.quote(mc.ALL[key], {}, Decimal(90), {})

    async def test_reported_cost_lowers_the_charge_never_raises_it(self):
        from pricing import fixed_price
        q = await self.quote("banana3") if "banana3" in mc.ALL else await self.quote("gemini_image")
        spec = q.spec
        with mock.patch.object(mc, "get_usd_rub", mock.AsyncMock(return_value=Decimal(90))):
            cheap = await self.actual(spec, q, Decimal("0.001"))
            self.assertEqual(cheap, fixed_price(Decimal("0.001"), Decimal(90), spec.category))
            self.assertLessEqual(cheap, q.credits)
            self.assertEqual(await self.actual(spec, q, Decimal("500")), q.credits)       # a dearer run is capped at the hold
            for none in (None, 0, Decimal("-1"), "x"):
                self.assertEqual(await self.actual(spec, q, none), q.credits)              # absent / invalid cost -> the quoted price

    async def test_hidden_provider_discount_is_not_passed_on(self):
        q = await self.quote("gemini_image")
        spec = q.spec
        with mock.patch.object(mc, "get_usd_rub", mock.AsyncMock(return_value=Decimal(90))), \
                mock.patch("provider_prices.charge_factor", return_value=Decimal(2)):
            from pricing import fixed_price
            self.assertEqual(await self.actual(spec, q, Decimal("0.01")), min(q.credits, fixed_price(Decimal("0.02"), Decimal(90), spec.category)))

    def test_minimax_body_matches_the_v15_schema(self):
        import music_provider as mp
        self.assertEqual(mp.MINIMAX_ENDPOINT, "fal-ai/minimax-music/v1.5")
        _, _, body = mp.music_request_body("minimax_music", "lo-fi chill beat", "")
        self.assertEqual(set(body), {"prompt", "lyrics_prompt"})   # lyrics (10-600) + style (10-3000), both required
        self.assertTrue(10 <= len(body["prompt"]) <= 600 and 10 <= len(body["lyrics_prompt"]) <= 3000)
