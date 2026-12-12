"""Adaptive dialog history (Sprint 5, section 3.1). Pure functions, no I/O.

Messages are single user/assistant turns; message and token limits apply together. Trimming drops the oldest
complete user+assistant pairs. Tokens are a deliberately conservative estimate (never below the real count).
"""
import math
from dataclasses import dataclass
from decimal import Decimal

from pricing import text_price

SYSTEM_TOKENS = 250        # system instruction + framing, counted on top of history and prompt
MAX_OUTPUT_TOKENS = 1000   # matches ai_provider.request_body max_tokens


@dataclass(frozen=True)
class Limits:
    messages: int
    tokens: int


@dataclass(frozen=True)
class Policy:
    base: Limits
    extended: Limits
    idle_hours: int


POLICIES = {
    "mass_text": Policy(Limits(16, 8000), Limits(32, 16000), 24),
    "flagship_text": Policy(Limits(30, 24000), Limits(60, 48000), 48),
}


def estimate_tokens(text: str) -> int:
    """Conservative: one token per 2 UTF-8 bytes of Latin / per 1 char of Cyrillic is an upper bound in practice."""
    return math.ceil(len(text.encode("utf-8")) / 2) + 4


def pairs(rows):
    """Chronological [{'role','content'}] -> list of (user, assistant) pairs; unpaired leftovers are ignored."""
    out, pending = [], None
    for row in rows:
        if row["role"] == "user":
            pending = row
        elif row["role"] == "assistant" and pending is not None:
            out.append((pending, row))
            pending = None
    return out


def select(rows, limits: Limits):
    """Newest whole pairs that fit both limits, chronological. Returns (messages, dropped_any)."""
    chosen, count, tokens = [], 0, 0
    all_pairs = pairs(rows)
    for user, assistant in reversed(all_pairs):
        cost = estimate_tokens(user["content"]) + estimate_tokens(assistant["content"])
        if count + 2 > limits.messages or tokens + cost > limits.tokens:
            break
        chosen.append((user, assistant))
        count += 2
        tokens += cost
    chosen.reverse()
    messages = [{"role": m["role"], "content": m["content"]} for pair in chosen for m in pair]
    return messages, len(chosen) < len(all_pairs)


def history_tokens(messages) -> int:
    return sum(estimate_tokens(m["content"]) for m in messages)


@dataclass(frozen=True)
class Plan:
    base: list                 # context for the regular variant
    extended: list | None      # larger context, only if it is really bigger and safely priceable
    over_base: bool            # history did not fit the base limits -> user must choose


def plan(rows, category: str, *, extension_priceable: bool) -> Plan:
    policy = POLICIES[category]
    base, over = select(rows, policy.base)
    extended = None
    if over and extension_priceable:
        ext, _ = select(rows, policy.extended)
        if len(ext) > len(base):
            extended = ext
    return Plan(base, extended, over)


def max_cost_usd(rates, context, prompt: str, *, request_usd=Decimal(0)) -> Decimal:
    """Upper bound: every input token billed at the full prompt rate (cache miss), full output allowance."""
    tokens_in = SYSTEM_TOKENS + history_tokens(context) + estimate_tokens(prompt)
    inp, out = rates
    return Decimal(str(inp)) * tokens_in + Decimal(str(out)) * MAX_OUTPUT_TOKENS + request_usd


def max_credits(rates, context, prompt, cbr, category, *, request_usd=Decimal(0)) -> int:
    return text_price(max_cost_usd(rates, context, prompt, request_usd=request_usd), cbr, category)


def is_idle(last_ai_at, now, category: str) -> bool:
    """True when the last AI reply is older than the category's reset window (datetimes, same tz handling)."""
    if last_ai_at is None:
        return False
    return (now - last_ai_at).total_seconds() > POLICIES[category].idle_hours * 3600
