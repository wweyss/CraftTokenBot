"""Pure financial projection for an already reconciled cohort/period.

No access to wallets, ledger, payment providers or prices. This adapter cannot
turn today's CT face value into historical revenue. The billing owner supplies
complete historical-value amounts in integer kopecks, or None when unknown.
"""
from dataclasses import dataclass, fields

from .domain import ratio


@dataclass(frozen=True)
class FinanceInputs:
    # Amounts on the same reporting scope and valuation basis.
    cash_receipts_kopecks: int | None = None
    cash_refunds_kopecks: int | None = None
    paid_consumption_kopecks: int | None = None
    consumed_revenue_reversals_kopecks: int | None = None
    api_actual_kopecks: int | None = None
    api_estimated_kopecks: int | None = None
    unvalued_api_operations: int | None = None
    # Subset of API costs already included in the fields above. Do not deduct twice.
    bonus_free_api_kopecks: int | None = None
    payment_fees_kopecks: int | None = None
    ad_spend_kopecks: int | None = None
    paying_users: int | None = None

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{f.name}: expected a nonnegative integer or None")
        if (self.bonus_free_api_kopecks is not None and self.api_actual_kopecks is not None
                and self.api_estimated_kopecks is not None and self.unvalued_api_operations == 0
                and self.bonus_free_api_kopecks > self.api_actual_kopecks + self.api_estimated_kopecks):
            raise ValueError("Bonus/free cost is a subset of generation costs")


def _difference(left, *right):
    return None if left is None or any(v is None for v in right) else left - sum(right)


def project_finance(data: FinanceInputs):
    """Separate cash flow from recognized paid consumption and marketing margin.

    Cash refunds for unused balance reduce receipts, not consumed revenue.
    A reversal of previously recognized consumption must be supplied separately.
    An API operation belongs to the actual OR estimated bucket, never both.
    Missing/unknown components block the margin and ROMI, not just cost labels.
    """
    revenue = _difference(data.paid_consumption_kopecks, data.consumed_revenue_reversals_kopecks)
    net_receipts = _difference(data.cash_receipts_kopecks, data.cash_refunds_kopecks)
    total_api = None
    if (data.unvalued_api_operations == 0 and data.api_actual_kopecks is not None
            and data.api_estimated_kopecks is not None):
        total_api = data.api_actual_kopecks + data.api_estimated_kopecks
    margin = _difference(revenue, total_api, data.payment_fees_kopecks)
    result = _difference(margin, data.ad_spend_kopecks)
    quality = None if margin is None else ("includes_estimates" if data.api_estimated_kopecks else "actual_costs")
    return {
        "cash_receipts_kopecks": data.cash_receipts_kopecks,
        "cash_refunds_kopecks": data.cash_refunds_kopecks,
        "net_cash_before_fees_kopecks": net_receipts,
        "paid_consumption_kopecks": data.paid_consumption_kopecks,
        "consumed_revenue_reversals_kopecks": data.consumed_revenue_reversals_kopecks,
        "recognized_revenue_kopecks": revenue,
        "api_actual_kopecks": data.api_actual_kopecks,
        "api_estimated_kopecks": data.api_estimated_kopecks,
        "unvalued_api_operations": data.unvalued_api_operations,
        "api_total_kopecks": total_api,
        "bonus_free_api_kopecks": data.bonus_free_api_kopecks,
        "payment_fees_kopecks": data.payment_fees_kopecks,
        "ad_spend_kopecks": data.ad_spend_kopecks,
        "contribution_margin_kopecks": margin,
        "margin_quality": quality,
        "financial_result_kopecks": result,
        "roas_pct": ratio(revenue, data.ad_spend_kopecks, 100),
        "romi_pct": ratio(result, data.ad_spend_kopecks, 100),
        "arppu_kopecks": ratio(revenue, data.paying_users),
    }
