import os
import asyncio
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import cbr_rate
import pricing
from pricing import actual_api_usd, calc_credits, fixed_price, start_cost_usd, text_price

RATES = (Decimal("0.000003"), Decimal("0.000015"))  # USD per token (Claude-like)


class PriceFormulaTests(unittest.TestCase):
    def test_formula_matches_spec(self):
        # 0.01 USD * (90*1.035) * 1.055 * 1.15 / (0.32*0.10) = 35.318... -> 36 (10 credits = 1 RUB)
        self.assertEqual(calc_credits("0.01", 90, "0.68"), 36)
        self.assertEqual(calc_credits("0.001", 90, "0.78"), 6)  # 0.1131 RUB / (0.22*0.10) = 5.14 -> 6

    def test_rounds_up(self):
        self.assertEqual(calc_credits(0, 85, "0.8"), 0)
        self.assertEqual(calc_credits("0.0000001", 85, "0.8"), 1)

    def test_margins_match_spec(self):
        self.assertEqual(pricing.MARGINS["mass_text"], Decimal("0.78"))
        self.assertEqual(pricing.MARGINS["flagship_text"], Decimal("0.75"))
        self.assertEqual(pricing.MARGINS["image"], Decimal("0.63"))
        self.assertEqual(pricing.MARGINS["image_pro"], Decimal("0.68"))
        self.assertEqual(pricing.MARGINS["video"], Decimal("0.48"))
        self.assertEqual(pricing.MARGINS["music"], Decimal("0.68"))
        self.assertEqual(pricing.MARGINS["voice"], Decimal("0.68"))
        self.assertEqual(pricing.NET_RUB_PER_CREDIT, Decimal("0.10"))

    def test_no_hardcoded_credit_prices(self):
        for name in ("MIN_CREDITS", "TOKEN_PRICES_USD", "DEFAULT_TOKEN_PRICE_USD"):
            self.assertFalse(hasattr(pricing, name), name)

    def test_category_minimums(self):
        self.assertEqual(text_price("0", 85, "mass_text"), 10)        # 1.00 RUB
        self.assertEqual(text_price("0", 85, "flagship_text"), 20)    # 2.00 RUB: the category floor
        self.assertEqual([text_price("0", 85, "flagship_text", x) for x in ("short", "medium", "long")], [20, 30, 40])  # a flagship answer is floored by its length preset
        self.assertEqual(text_price("0", 85, "mass_text", "long"), 10)  # mass text has no length floor
        self.assertEqual(fixed_price("0", 85, "video"), 1)            # no category minimum: only the one-credit floor
        self.assertEqual(text_price("0.01", 90, "flagship_text"), 46)
        self.assertEqual(fixed_price("0.15", 90, "video"), calc_credits("0.15", 90, "0.48"))

    def test_start_price_scales_with_rates(self):
        self.assertEqual(start_cost_usd(RATES), Decimal("0.0072"))

    def test_usage_cost_preferred_else_tokens(self):
        self.assertEqual(actual_api_usd({"cost": 0.0123}, RATES), Decimal("0.0123"))
        self.assertEqual(actual_api_usd({"prompt_tokens": 1000, "completion_tokens": 1000}, RATES), Decimal("0.018"))
        self.assertEqual(actual_api_usd(None, RATES), Decimal(0))
        self.assertEqual(actual_api_usd({"cost": -1, "prompt_tokens": 1000000}, RATES), Decimal(3))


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


class CreditsToRubTests(unittest.TestCase):
    def test_ten_coins_is_one_ruble(self):
        self.assertEqual(pricing.credits_to_rub(10), 1.0)
        self.assertEqual(pricing.credits_to_rub(0), 0.0)
        self.assertEqual(pricing.credits_to_rub(1234), 123.4)

    def test_admin_finance_has_no_legacy_rate(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "web_admin.py"), encoding="utf-8").read()
        self.assertNotIn('* 0.5', src)
        self.assertNotIn('0,50 ₽', src)
        self.assertIn("credits_to_rub", src)
