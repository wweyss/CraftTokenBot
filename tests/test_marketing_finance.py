import unittest
from dataclasses import replace

from marketing.finance import FinanceInputs, project_finance


class FinanceProjectionTests(unittest.TestCase):
    def setUp(self):
        self.data = FinanceInputs(cash_receipts_kopecks=20000, cash_refunds_kopecks=3000,
            paid_consumption_kopecks=12000, consumed_revenue_reversals_kopecks=1000,
            api_actual_kopecks=3000, api_estimated_kopecks=1000, unvalued_api_operations=0,
            bonus_free_api_kopecks=500, payment_fees_kopecks=500, ad_spend_kopecks=5000, paying_users=2)

    def test_receipts_not_revenue_and_bonus_not_double_counted(self):
        result = project_finance(self.data)
        self.assertEqual(result["net_cash_before_fees_kopecks"], 17000)
        self.assertEqual(result["recognized_revenue_kopecks"], 11000)
        self.assertEqual(result["api_total_kopecks"], 4000)
        self.assertEqual(result["contribution_margin_kopecks"], 6500)
        self.assertEqual(result["financial_result_kopecks"], 1500)
        self.assertEqual(result["roas_pct"], 220)
        self.assertEqual(result["romi_pct"], 30)
        self.assertEqual(result["arppu_kopecks"], 5500)
        self.assertEqual(result["margin_quality"], "includes_estimates")

    def test_unknown_cost_or_fees_blocks_margin_not_cash(self):
        for incomplete in (replace(self.data, unvalued_api_operations=1),
                           replace(self.data, unvalued_api_operations=None),
                           replace(self.data, api_estimated_kopecks=None),
                           replace(self.data, payment_fees_kopecks=None)):
            result = project_finance(incomplete)
            self.assertIsNone(result["contribution_margin_kopecks"])
            self.assertIsNone(result["romi_pct"])
            self.assertEqual(result["net_cash_before_fees_kopecks"],17000)

    def test_actual_zero_and_negative_margin(self):
        data = FinanceInputs(cash_receipts_kopecks=0,cash_refunds_kopecks=0,
            paid_consumption_kopecks=0,consumed_revenue_reversals_kopecks=0,
            api_actual_kopecks=100,api_estimated_kopecks=0,unvalued_api_operations=0,
            bonus_free_api_kopecks=100,payment_fees_kopecks=0,ad_spend_kopecks=100)
        result = project_finance(data)
        self.assertEqual(result["margin_quality"],"actual_costs")
        self.assertEqual(result["romi_pct"],-200)
        self.assertEqual(result["roas_pct"],0)
        self.assertIsNone(project_finance(replace(data,ad_spend_kopecks=0))["romi_pct"])

    def test_unknown_receipt_and_revenue_are_separate(self):
        result = project_finance(replace(self.data, paid_consumption_kopecks=None))
        self.assertEqual(result["net_cash_before_fees_kopecks"],17000)
        self.assertIsNone(result["recognized_revenue_kopecks"])
        self.assertIsNone(result["roas_pct"])
        self.assertIsNone(result["romi_pct"])

    def test_reject_invalid_values_and_impossible_subset(self):
        for value in (True, 1.5, -1):
            with self.assertRaises(ValueError):
                FinanceInputs(cash_receipts_kopecks=value)
        with self.assertRaises(ValueError):
            replace(self.data, bonus_free_api_kopecks=4001)
