"""Single registry of every model GPT Studio sells. No credit prices live here: only USD
fallbacks (used when OpenRouter's price list is unreachable) and target margin categories.
Credit prices are computed on the fly: live USD tariff x CBR rate x margin (see pricing.py)."""
import os
from dataclasses import dataclass
from decimal import Decimal

import openrouter_pricing
from cbr_rate import get_usd_rub
from pricing import PAID_ONLY_CATEGORIES, fixed_price, start_cost_usd, text_price


@dataclass(frozen=True)
class ModelSpec:
    key: str                      # stable slot / button key
    kind: str                     # text | image | video | music
    model: str                    # preferred OpenRouter (or fal) model ID
    title: str
    category: str                 # pricing.MARGINS key
    desc: str = ""
    glyph: str = ""
    bonus_ok: bool = False        # text only: may be paid with bonus_credits
    reserves: tuple = ()          # same-family backup IDs if `model` is not in the OpenRouter API
    fallback_usd: Decimal | None = None   # flat USD per generation
    fallback_rates: tuple | None = None   # text: USD per 1M tokens (prompt, completion)

    @property
    def paid_only(self):
        return self.category in PAID_ONLY_CATEGORIES and not self.bonus_ok


def _m(value):
    return Decimal(value) / Decimal(1_000_000)


TEXT = (
    ModelSpec("primary", "text", "deepseek/deepseek-chat", "DeepSeek V4", "mass_text", "Диалоги · код · идеи", "D",
              bonus_ok=True, reserves=("deepseek/deepseek-chat-v3.1", "deepseek/deepseek-v3.2"), fallback_rates=("0.30", "1.20")),
    ModelSpec("gemini", "text", "google/gemini-2.5-flash", "Gemini Flash", "mass_text", "Быстрые ответы · длинный контекст", "G",
              bonus_ok=True, reserves=("google/gemini-2.0-flash-001",), fallback_rates=("0.30", "2.50")),
    ModelSpec("r1", "text", "deepseek/deepseek-r1", "DeepSeek R1 Логика", "mass_text", "Рассуждения · задачи · математика", "R",
              bonus_ok=True, reserves=("deepseek/deepseek-r1-0528",), fallback_rates=("0.55", "2.19")),
    ModelSpec("gpt4o", "text", "openai/gpt-4o", "GPT Flagship", "flagship_text", "Универсальный флагман", "GPT",
              reserves=("openai/gpt-4o-2024-11-20", "openai/gpt-4.1"), fallback_rates=("2.50", "10")),
    ModelSpec("claude", "text", "anthropic/claude-sonnet-4.6", "Claude Sonnet", "flagship_text", "Анализ · тексты · код", "✳",
              reserves=("anthropic/claude-sonnet-4.5", "anthropic/claude-sonnet-4"), fallback_rates=("3", "15")),
)

IMAGE = (
    ModelSpec("flux", "image", "black-forest-labs/flux.1-schnell", "Быстрый арт", "image", "Быстрая генерация", "F",
              reserves=("bytedance-seed/seedream-5.0-flash",), fallback_usd=Decimal("0.018")),
    ModelSpec("gemini_image", "image", "google/gemini-2.5-flash-image", "Фотореализм и текст", "image",
              "Реализм и надписи", "G", reserves=("google/gemini-3.1-flash-image",), fallback_usd=Decimal("0.067")),
    ModelSpec("gpt_image", "image", "openai/gpt-5-image-mini", "Премиум-дизайн", "image", "Дизайн и иллюстрации", "P",
              reserves=("google/gemini-2.5-flash-image",), fallback_usd=Decimal("0.080")),
)

VIDEO = (
    ModelSpec("wan", "video", "alibaba/wan-2.1", "Быстрое видео", "video", "5 секунд", "W",
              reserves=("alibaba/happywan",), fallback_usd=Decimal("0.15")),
    ModelSpec("hailuo", "video", "minimax/hailuo-01", "Кино и физика", "video", "5 секунд", "H",
              reserves=("minimax/hailuo-3",), fallback_usd=Decimal("0.60")),
    ModelSpec("veo", "video", "google/veo-2", "Veo HD", "video", "5 секунд", "V",
              reserves=("google/veo-3.1",), fallback_usd=Decimal("1.00")),
)

FAL_MODEL = "fal-ai/ace-step"
MUSIC = (
    ModelSpec("song", "music", FAL_MODEL, "Песня со словами", "music", "🎤 Вокал и текст", "♪", fallback_usd=Decimal("0.05")),
    ModelSpec("beat", "music", FAL_MODEL, "Минус / Бит", "music", "🎹 Инструментал", "♪", fallback_usd=Decimal("0.035")),
)

# Photo editor: all four actions go to the same image model with a hidden system prompt.
EDITOR_SPEC = IMAGE[1]
EDIT_ACTIONS = {
    "rmbg": ("✂️ Удалить фон",
             "Remove the background from the provided image. Keep the main subject exactly as is with clean edges "
             "and place it on a plain transparent-looking white background."),
    "hd": ("✨ Улучшить качество (HD)",
           "Enhance the provided image: increase sharpness, restore details, reduce noise and artifacts, "
           "improve lighting. Do not change composition, faces or content."),
    "anime": ("🎨 Аниме / 3D стиль",
              "Redraw the provided image in a polished anime / 3D animation style while keeping the same subject, "
              "pose and composition."),
    "custom": ("✏️ Изменить по описанию",
               "Edit the provided image strictly according to the user's instruction below. Keep everything "
               "else unchanged."),
}

ALL = {spec.key: spec for spec in (*TEXT, *IMAGE, *VIDEO, *MUSIC)}
TEXT_BY_KEY = {spec.key: spec for spec in TEXT}
TEXT_BY_MODEL = {spec.model: spec for spec in TEXT}
LEGACY_SLOTS = {"gpt": "primary"}  # slots stored before the Sprint 3 catalog


def fal_enabled() -> bool:
    return bool(os.getenv("FAL_KEY", "").strip())


def text_spec(slot):
    return TEXT_BY_KEY.get(LEGACY_SLOTS.get(slot, slot))


@dataclass(frozen=True)
class Quote:
    spec: ModelSpec
    model: str          # effective model ID (reserve family member if the preferred slug is gone)
    api_usd: Decimal    # USD behind the price (start estimate for text)
    credits: int
    rates: tuple | None = None   # text: (USD/prompt token, USD/completion token)


def effective_usd(api_usd, fallback_usd):
    """Fixed-price categories never go below the model's fallback: OpenRouter reports 0 for many multimodal image models."""
    api = Decimal(api_usd) if api_usd is not None and Decimal(api_usd) > 0 else Decimal(0)
    return max(api, Decimal(fallback_usd))


async def quote(spec: ModelSpec, catalog=None, cbr=None) -> Quote:
    """Resolve the model against the live OpenRouter catalog and price it dynamically."""
    if catalog is None:
        catalog = await openrouter_pricing.get_catalog()
    cbr = cbr if cbr is not None else await get_usd_rub()
    if spec.kind == "music":
        usd, model, rates = effective_usd(None, spec.fallback_usd), spec.model, None
    else:
        model = openrouter_pricing.pick_model(catalog, spec.model, spec.reserves)
        if spec.kind == "text":
            rates = openrouter_pricing.token_rates(catalog, model) or tuple(_m(x) for x in spec.fallback_rates)
            usd = start_cost_usd(rates)
        else:
            rates = None
            api_usd = openrouter_pricing.flat_usd(catalog, model) if model in (catalog or {}) else None
            usd = effective_usd(api_usd, spec.fallback_usd)
    price = text_price if spec.kind == "text" else fixed_price
    return Quote(spec, model, Decimal(usd), price(usd, cbr, spec.category), rates)


async def storefront() -> list[dict]:
    """Compact, display-only price list embedded in the signed Mini App payload."""
    catalog = await openrouter_pricing.get_catalog()
    cbr = await get_usd_rub()
    music_on = fal_enabled()
    items = []
    for spec in (*TEXT, *IMAGE, *VIDEO, *MUSIC):
        q = await quote(spec, catalog, cbr)
        item = {"key": spec.key, "kind": spec.kind, "name": spec.title, "desc": spec.desc, "glyph": spec.glyph,
                "price": q.credits, "paid_only": spec.paid_only, "bonus_ok": spec.bonus_ok and not spec.paid_only,
                "from": spec.kind == "text"}
        if spec.kind == "music" and not music_on:
            item["soon"] = True
        items.append(item)
    edit = await quote(EDITOR_SPEC, catalog, cbr)
    items.append({"key": "edit", "kind": "edit", "name": "Фоторедактор", "desc": "Фон · HD · стиль · правка по описанию",
                  "glyph": "🪄", "price": edit.credits, "paid_only": True, "bonus_ok": False, "from": False})
    return items


def price_label(item: dict) -> str:
    """'от 2 🪙' for text, '13 🪙' for fixed-price operations, 'Скоро' for unavailable music."""
    if item.get("soon"):
        return "Скоро"
    return ("от " if item.get("from") else "") + f"{item['price']} 🪙"
