"""Tokenomics V2 price formula (see docs/TOKENOMICS_V2.md). Pure functions, no I/O."""
import math
from decimal import Decimal

SPREAD = Decimal("1.035")
GATEWAY_FEE = Decimal("1.055")
VOLATILITY_BUFFER = Decimal("1.15")
NET_RUB_PER_CREDIT = Decimal("0.50")

MARGINS = {
    "mass_text": Decimal("0.80"),
    "flagship_text": Decimal("0.68"),
    "image": Decimal("0.68"),
    "video": Decimal("0.48"),
}
MIN_CREDITS = {"mass_text": 2, "flagship_text": 7}
# Models that may only be paid from paid_credits.
PAID_ONLY_CATEGORIES = {"flagship_text", "image", "video"}
# Per-million-token USD prices (input, output) used when OpenRouter omits usage.cost.
TOKEN_PRICES_USD = {
    "anthropic/claude-sonnet-4.6": (Decimal("3"), Decimal("15")),
    "openai/gpt-4o": (Decimal("2.5"), Decimal("10")),
    "google/gemini-2.5-pro": (Decimal("1.25"), Decimal("10")),
    "deepseek/deepseek-chat": (Decimal("0.3"), Decimal("1.2")),
    "mistralai/mistral-nemo": (Decimal("0.02"), Decimal("0.04")),
    "openai/gpt-oss-20b": (Decimal("0.03"), Decimal("0.14")),
}
DEFAULT_TOKEN_PRICE_USD = (Decimal("0.3"), Decimal("1.2"))


def calc_credits(api_usd, cbr_usd, margin) -> int:
    """ROUNDUP((API_USD * (CBR_USD * 1.035) * 1.055 * 1.15) / ((1 - margin) * 0.50))."""
    margin = Decimal(str(margin))
    if not 0 <= margin < 1:
        raise ValueError("margin must be in [0, 1)")
    cost_rub = Decimal(str(api_usd)) * (Decimal(str(cbr_usd)) * SPREAD) * GATEWAY_FEE * VOLATILITY_BUFFER
    return math.ceil(cost_rub / ((1 - margin) * NET_RUB_PER_CREDIT))


def text_price(api_usd, cbr_usd, category) -> int:
    """Credits for a text answer, never below the model minimum."""
    return max(MIN_CREDITS[category], calc_credits(api_usd, cbr_usd, MARGINS[category]))


def tokens_cost_usd(model, prompt_tokens, completion_tokens) -> Decimal:
    inp, out = TOKEN_PRICES_USD.get(model.split(":", 1)[0], DEFAULT_TOKEN_PRICE_USD)
    return (inp * int(prompt_tokens) + out * int(completion_tokens)) / Decimal(1_000_000)


def actual_api_usd(model, usage) -> Decimal:
    """usage.cost if OpenRouter returned it, else computed from token counts."""
    usage = usage if isinstance(usage, dict) else {}
    cost = usage.get("cost")
    if isinstance(cost, (int, float, str)) and not isinstance(cost, bool):
        try:
            value = Decimal(str(cost))
            if value >= 0:
                return value
        except ArithmeticError:
            pass
    return tokens_cost_usd(model, usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0)
