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
