import os
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import provider_balances as pb


class ProviderBalancesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        pb._memory.clear()
        pb._cache.update(at=0.0, rows=[])

    def test_threshold_precedence(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pb.threshold_usd("kie"), Decimal(10))
        with patch.dict(os.environ, {"PROVIDER_LOW_BALANCE_USD": "5", "KIE_LOW_BALANCE_USD": "2"}, clear=True):
            self.assertEqual(pb.threshold_usd("kie"), Decimal(2))
            self.assertEqual(pb.threshold_usd("openrouter"), Decimal(5))
        with patch.dict(os.environ, {"KIE_LOW_BALANCE_USD": "bad", "PROVIDER_LOW_BALANCE_USD": "-1"}, clear=True):
            self.assertEqual(pb.threshold_usd("kie"), Decimal(10))

    def test_parsers(self):
        self.assertEqual(pb.parse_kie({"code": 200, "data": 2000}), Decimal(10))
        self.assertIsNone(pb.parse_kie({"code": 401, "data": 5}))
        self.assertIsNone(pb.parse_kie({"data": "x"}))
        self.assertEqual(pb.parse_deepseek({"balance_infos": [{"currency": "USD", "total_balance": "7.5"}]}), Decimal("7.5"))
        self.assertIsNone(pb.parse_deepseek({"balance_infos": [{"currency": "CNY", "total_balance": "7.5"}]}))

    async def test_fetch_all_marks_na_and_nokey(self):
        env = {"FAL_KEY": "k", "KIE_API_KEY": "k"}
        with patch.dict(os.environ, env, clear=True), patch.object(pb, "_fetch_one", AsyncMock(return_value=Decimal(3))):
            rows = {r["name"]: r for r in await pb.fetch_all()}
        self.assertEqual(rows["fal"]["status"], "na")
        self.assertEqual(rows["openrouter"]["status"], "nokey")
        self.assertEqual(rows["kie"]["status"], "low")
        with patch.dict(os.environ, env, clear=True), patch.object(pb, "_fetch_one", AsyncMock(side_effect=OSError)):
            self.assertEqual({r["name"]: r for r in await pb.fetch_all()}["kie"]["status"], "error")

    async def test_cooldown_and_reset(self):
        rows = [{"name": "kie", "label": "Kie", "status": "low", "balance_usd": 1.0, "threshold_usd": 10.0}]
        notify = AsyncMock()
        fetch = AsyncMock(return_value=rows)
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(await pb.check_once(notify, fetch=fetch), ["kie"])
            self.assertEqual(await pb.check_once(notify, fetch=fetch), [])
            self.assertEqual(notify.await_count, 1)
            await pb.check_once(notify, fetch=AsyncMock(return_value=[{**rows[0], "status": "ok", "balance_usd": 50.0}]))
            self.assertEqual(await pb.check_once(notify, fetch=fetch), ["kie"])
            self.assertIn("$1.00", notify.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
