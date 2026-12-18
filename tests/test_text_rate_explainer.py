import inspect
import unittest
from decimal import Decimal
from unittest import mock

import models_catalog as mc
import web_jobs


class RateDisplayTests(unittest.TestCase):
    def test_rate500_is_blend_of_input_and_output(self):
        self.assertEqual(mc.rate500([0.01, 0.04, 0]), 11.0)   # 300*0.01 + 200*0.04
        self.assertEqual(mc.rate500([0, 0, 0]), 0.01)         # never shown as zero

    def test_rate500_ignores_per_request_fee(self):
        self.assertEqual(mc.rate500([0.01, 0.04, 999]), 11.0)


class ReserveIsServerSideTests(unittest.IsolatedAsyncioTestCase):
    async def budget(self, balance, **kw):
        class DB:
            async def balances(self, uid):
                return {"balance": balance, "paid_credits": balance}
        jobs = web_jobs.WebJobs.__new__(web_jobs.WebJobs)
        jobs.db = DB()
        spec = mc.ALL["gpt4o"]
        q = mc.Quote(spec, spec.model, Decimal("0.001"), 20, ((Decimal("0.0000025")), Decimal("0.00001")), True, True, Decimal(0), 128000, ceiling=400)
        with mock.patch.object(mc, "get_usd_rub", mock.AsyncMock(return_value=Decimal(90))):
            return await jobs._text_budget(1, spec, q, "привет", [], 0, True, "long", **kw)

    def test_reserve_takes_no_client_price(self):
        params = inspect.signature(web_jobs.WebJobs._text_budget).parameters
        for name in params:
            self.assertNotIn("rate", name)
            self.assertNotIn("price", name)
            self.assertNotIn("credits", name)

    async def test_reserve_never_exceeds_balance_or_model_ceiling(self):
        got = await self.budget(10**6)
        self.assertLessEqual(got["credits"], 400)
        low = await self.budget(30)
        self.assertTrue(low is None or low["credits"] <= 30)   # None = refused up front

    def test_rate500_is_not_a_billing_input(self):
        src = inspect.getsource(web_jobs)
        self.assertNotIn("rate500", src)


if __name__ == "__main__":
    unittest.main()
