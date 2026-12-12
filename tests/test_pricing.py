import asyncio
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import cbr_rate
from ai_provider import CLAUDE_MODEL, AIConfig, request_body
from pricing import actual_api_usd, calc_credits, text_price


class PriceFormulaTests(unittest.TestCase):
    def test_formula_matches_spec(self):
        # 0.01 USD * (90*1.035) * 1.055 * 1.15 / (0.32*0.5) = 7.0636... -> 8
        self.assertEqual(calc_credits("0.01", 90, "0.68"), 8)
        self.assertEqual(calc_credits("0.001", 90, "0.80"), 2)  # 1.13 -> 2
    def test_rounds_up(self):
        self.assertEqual(calc_credits(0, 85, "0.8"), 0)
        self.assertEqual(calc_credits("0.0000001", 85, "0.8"), 1)

    def test_minimums(self):
        self.assertEqual(text_price("0", 85, "mass_text"), 2)
        self.assertEqual(text_price("0", 85, "flagship_text"), 7)
        self.assertEqual(text_price("0.01", 90, "flagship_text"), 8)

    def test_usage_cost_preferred_else_tokens(self):
        self.assertEqual(actual_api_usd(CLAUDE_MODEL, {"cost": 0.0123}), Decimal("0.0123"))
        got = actual_api_usd(CLAUDE_MODEL, {"prompt_tokens": 1000, "completion_tokens": 1000})
        self.assertEqual(got, Decimal("0.018"))
        self.assertEqual(actual_api_usd(CLAUDE_MODEL, None), Decimal(0))
        self.assertEqual(actual_api_usd(CLAUDE_MODEL, {"cost": -1, "prompt_tokens": 1000000}), Decimal(3))


class RoutePolicyTests(unittest.TestCase):
    def test_claude_is_paid_only_with_min_7(self):
        routes = AIConfig("k", "mistralai/mistral-nemo").routes()
        self.assertTrue(routes["claude"].paid_only())
        self.assertEqual(routes["claude"].price(), 7)
        self.assertFalse(routes["primary"].paid_only())
        self.assertEqual(routes["primary"].price(), 2)

    def test_body_requests_usage_cost(self):
        self.assertEqual(request_body(AIConfig("k", CLAUDE_MODEL), "fast", [], "hi")["usage"], {"include": True})


class CbrRateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cbr_rate._memory["last"] = None
        patcher = patch.object(cbr_rate, "_client", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_live_rate(self):
        with patch.object(cbr_rate, "_fetch", AsyncMock(return_value=Decimal("91.5"))):
            self.assertEqual(await cbr_rate.get_usd_rub(), Decimal("91.5"))

    async def test_fallback_85_then_last_known(self):
        with patch.object(cbr_rate, "_fetch", AsyncMock(side_effect=OSError)):
            self.assertEqual(await cbr_rate.get_usd_rub(), Decimal("85.0"))
        cbr_rate._memory["last"] = Decimal("92")
        with patch.object(cbr_rate, "_fetch", AsyncMock(side_effect=OSError)):
            self.assertEqual(await cbr_rate.get_usd_rub(), Decimal("92"))

    async def test_redis_cache_hit_skips_network_and_miss_stores_6h(self):
        redis = AsyncMock()
        redis.get.return_value = "90.1"
        with patch.object(cbr_rate, "_client", return_value=redis), patch.object(cbr_rate, "_fetch", AsyncMock(side_effect=AssertionError)):
            self.assertEqual(await cbr_rate.get_usd_rub(), Decimal("90.1"))
        redis = AsyncMock()
        redis.get.return_value = None
        with patch.object(cbr_rate, "_client", return_value=redis), patch.object(cbr_rate, "_fetch", AsyncMock(return_value=Decimal("88"))):
            await cbr_rate.get_usd_rub()
        redis.set.assert_any_call("cbr:usd_rub", "88", ex=21600)

    async def test_redis_last_value_used_when_cbr_down(self):
        redis = AsyncMock()
        redis.get.side_effect = lambda key: None if key == cbr_rate.CACHE_KEY else "93.2"
        with patch.object(cbr_rate, "_client", return_value=redis), patch.object(cbr_rate, "_fetch", AsyncMock(side_effect=OSError)):
            self.assertEqual(await cbr_rate.get_usd_rub(), Decimal("93.2"))


if __name__ == "__main__":
    unittest.main()
