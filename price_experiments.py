"""Deterministic cohort price test for Kie.ai-served image models (settings in app_settings: `price_experiments`).

Every user falls into one of three arms by sha256(experiment id : user id); the arm only changes the TARGET MARGIN of the credit formula
(pricing.calc_credits), never the provider cost, so the price always stays above the live cost. The price shown to the user is the price
charged: the quote of an arm is frozen with the job (params.quote.exp / arm) and the same quote is re-made at execution.
"""
import hashlib
import json
import logging
import re
from decimal import Decimal, InvalidOperation

log = logging.getLogger(__name__)

SETTING = "price_experiments"
ARMS = ("A", "B", "C")
DEFAULT_ARMS = {"A": "0.68", "B": "0.75", "C": "0.80"}
MIN_MARGIN, MAX_MARGIN = Decimal("0.40"), Decimal("0.90")   # never sell near cost, never an absurd price
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")

_state = {"exp": None}   # {"id", "active", "keys": [catalog keys], "arms": {"A": Decimal, ...}}


def parse(data):
    """Validate a stored / submitted experiment; ValueError on anything malformed. Returns the normalised dict (arms as Decimal)."""
    if not isinstance(data, dict):
        raise ValueError("experiment must be an object")
    exp_id = data.get("id")
    if not isinstance(exp_id, str) or not ID_RE.fullmatch(exp_id):
        raise ValueError("bad id")
    keys = data.get("keys")
    if not isinstance(keys, list) or not keys or len(keys) > 20 or not all(isinstance(k, str) and ID_RE.fullmatch(k) for k in keys):
        raise ValueError("bad keys")
    arms_in = data.get("arms") or DEFAULT_ARMS
    if not isinstance(arms_in, dict) or set(arms_in) != set(ARMS):
        raise ValueError("arms must be A, B and C")
    arms = {}
    for arm in ARMS:
        try:
            value = Decimal(str(arms_in[arm]))
        except (InvalidOperation, ValueError):
            raise ValueError("bad margin") from None
        if not MIN_MARGIN <= value <= MAX_MARGIN:
            raise ValueError("margin out of range")
        arms[arm] = value
    return {"id": exp_id, "active": data.get("active") is True, "keys": list(dict.fromkeys(keys)), "arms": arms}


def serialize(exp):
    return json.dumps({"id": exp["id"], "active": exp["active"], "keys": exp["keys"], "arms": {a: str(m) for a, m in exp["arms"].items()}}, separators=(",", ":"))


def set_state(exp):
    _state["exp"] = exp


def current():
    return _state["exp"]


async def load(db):
    """Load the saved experiment into memory (never raises: a broken value simply means no experiment)."""
    try:
        raw = (await db.get_settings(SETTING)).get(SETTING)
        _state["exp"] = parse(json.loads(raw)) if raw else None
    except Exception:
        _state["exp"] = None
        log.warning("price experiment was not loaded", exc_info=True)


async def save(db, exp):
    await db.set_setting(SETTING, serialize(exp) if exp else "")
    _state["exp"] = exp


def arm_of(exp_id, user_id) -> str:
    """Deterministic arm of a user: the same user always lands in the same arm of the same experiment."""
    digest = hashlib.sha256(f"{exp_id}:{int(user_id)}".encode()).digest()
    return ARMS[int.from_bytes(digest[:8], "big") % len(ARMS)]


def serves_kie(spec, tier=False) -> bool:
    """The model is really sold through Kie.ai right now: its Kie-only resolution tier, or the admin switched the slot to Kie."""
    import provider_prices
    if getattr(spec, "kind", None) != "image":
        return False
    if tier and getattr(spec, "res_route", "") == "kie":
        return True
    return provider_prices.primary_provider(spec) == "kie"


def assignment(spec, user_id, tier=False):
    """(experiment id, arm, margin) of this user for this model, or None (no active experiment / not a listed Kie-served image model / no user)."""
    exp = _state["exp"]
    if not exp or not exp["active"] or user_id is None or spec.key not in exp["keys"] or not serves_kie(spec, tier):
        return None
    arm = arm_of(exp["id"], user_id)
    return exp["id"], arm, exp["arms"][arm]
