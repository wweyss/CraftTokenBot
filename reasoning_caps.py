"""Real reasoning capabilities of chat models (never guessed from marketing names).

* reasoning_supported      — the model's own OpenRouter id lists `reasoning` in `supported_parameters` (GET /api/v1/models);
* reasoning_off_supported  — the model accepts `reasoning={"effort": "none"}` (a probe, see scripts/probe_reasoning.py, or a learned
  400 rejection at request time). Without evidence the catalog default holds: hybrid (toggleable) models allow OFF, always-on ones do not.

Both flags are persisted per model id (table model_reasoning_caps) and kept in memory for the synchronous pricing / request code.
"""
import logging

log = logging.getLogger(__name__)
_CAPS = {}        # model id -> {"supported": bool | None, "off": bool | None}
_DIRTY = set()    # ids learned at request time, waiting to be persisted


def parse_support(payload) -> dict:
    """{openrouter id: bool} — whether `reasoning` is among the model's supported_parameters."""
    out = {}
    for row in (payload.get("data") if isinstance(payload, dict) else None) or []:
        if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("supported_parameters"), list):
            out[row["id"]] = "reasoning" in row["supported_parameters"]
    return out


def load(rows):
    """rows: [{model_id, reasoning_supported, reasoning_off_supported}] from the database."""
    for r in rows or []:
        _CAPS[r["model_id"]] = {"supported": r["reasoning_supported"], "off": r["reasoning_off_supported"]}


def observe_support(support):
    """Apply a fresh {id: bool} metadata map (keeps any known OFF verdict)."""
    for slug, flag in (support or {}).items():
        row = _CAPS.setdefault(slug, {"supported": None, "off": None})
        if row["supported"] != flag:
            row["supported"] = flag
            _DIRTY.add(slug)


def learn_off_rejected(slug):
    """OpenRouter answered 400 to reasoning.effort='none': that model id cannot be switched OFF."""
    row = _CAPS.setdefault(slug, {"supported": None, "off": None})
    if row["off"] is not False:
        row["off"] = False
        _DIRTY.add(slug)


def caps(spec, slug=None):
    """(reasoning_supported, reasoning_off_supported) of the model that really serves `spec` (a reserve id may differ from spec.model)."""
    row = _CAPS.get(slug or spec.model) or _CAPS.get(spec.model) or {}
    default_mode = getattr(spec, "reasoning", "none")
    supported = row.get("supported") if row.get("supported") is not None else default_mode != "none"
    off = row.get("off") if row.get("off") is not None else default_mode == "toggleable"
    if default_mode == "always_on":
        off = False
    return bool(supported), bool(off) and bool(supported)


def mode(spec, slug=None) -> str:
    """'none' (omit `reasoning` completely) | 'always_on' | 'toggleable' (levels; OFF only when reasoning_off_supported)."""
    supported, _ = caps(spec, slug)
    if not supported:
        return "none"
    return "always_on" if getattr(spec, "reasoning", "none") == "always_on" else "toggleable"


async def persist(db):
    """Write the ids whose flags changed (never raises)."""
    try:
        ids, _DIRTY_copy = list(_DIRTY), None
        if not ids:
            return
        await db.save_reasoning_caps([(i, _CAPS[i]["supported"], _CAPS[i]["off"]) for i in ids])
        _DIRTY.difference_update(ids)
    except Exception:
        log.warning("reasoning capabilities were not saved", exc_info=True)


async def refresh(db, support=None):
    """Load the saved flags, merge fresh OpenRouter metadata, save the changes."""
    try:
        load(await db.load_reasoning_caps())
        observe_support(support)
    except Exception:
        log.warning("reasoning capabilities refresh failed", exc_info=True)
    await persist(db)
