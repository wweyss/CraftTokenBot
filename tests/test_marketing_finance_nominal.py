"""Regression for the stale x0.50 CT factor in the legacy admin projections."""
import csv
import datetime as dt
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pricing
from web_admin import AdminMixin, MSK


class FakeAdmin(AdminMixin):
    async def admin_gate(self, request, write):
        return 1, None


class FinanceNominalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = FakeAdmin()
        self.day = dt.datetime.now(MSK).date()
        self.admin.db = SimpleNamespace(
            finance_rows=AsyncMock(return_value=[(self.day, "test-model", 1.0, 10000)]),
            audit=AsyncMock(),
        )

    @patch("web_admin.get_usd_rub", new_callable=AsyncMock, return_value=100)
    async def test_csv_uses_current_nominal_credit_rate(self, _rate):
        request = SimpleNamespace(query={"from": self.day.isoformat(), "to": self.day.isoformat()})
        res = await self.admin.admin_finance_csv(request)
        rows = list(csv.reader(io.StringIO(res.body.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(rows[1][1], f"{10000 * pricing.NET_RUB_PER_CREDIT:.2f}")
        self.assertEqual(rows[1][8], "900.00")
        self.assertIn("10 монеток = 1 ₽", rows[-1][0])
        self.assertIn("оценочная", rows[-1][0])

    @patch("web_admin.get_usd_rub", new_callable=AsyncMock, return_value=100)
    async def test_chart_uses_same_rate_as_csv(self, _rate):
        data = await self.admin.finance_charts()
        row = next(r for r in data["series"] if r["day"] == self.day.isoformat())
        self.assertEqual(row["spent_credits"], 10000)
        self.assertEqual(row["margin_usd"], 9.0)
