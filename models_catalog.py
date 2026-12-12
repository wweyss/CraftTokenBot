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
    brand: str = ""               # local SVG icon id in the Mini App
    request_usd: Decimal = Decimal(0)     # text: per-request search surcharge (conservative tier) added to the cost
    window: int = 32000           # text: context window used only when the live list has none (deliberately small)
    legacy_media: bool = False    # photo/video sold before Sprint 5: stays sellable without a specialised-catalog entry

    @property
    def paid_only(self):
        return self.category in PAID_ONLY_CATEGORIES and not self.bonus_ok


def _m(value):
    return Decimal(value) / Decimal(1_000_000)


TEXT = (
    ModelSpec("primary", "text", "deepseek/deepseek-chat", "DeepSeek V4", "mass_text",
              "DeepSeek V4 • Быстрые диалоги, код и повседневные задачи", "D", brand="deepseek",
              bonus_ok=True, reserves=("deepseek/deepseek-chat-v3.1", "deepseek/deepseek-v3.2"), fallback_rates=("0.30", "1.20")),
    ModelSpec("gemini", "text", "google/gemini-2.5-flash", "Gemini 2.5 Flash", "mass_text",
              "Google Gemini Flash • Мгновенные ответы и огромный контекст", "G", brand="google",
              bonus_ok=True, reserves=("google/gemini-2.0-flash-001",), fallback_rates=("0.30", "2.50")),
    ModelSpec("r1", "text", "deepseek/deepseek-r1", "DeepSeek R1 Логика", "mass_text",
              "DeepSeek R1 • Пошаговое рассуждение, математика и сложный код", "R", brand="deepseek",
              bonus_ok=True, reserves=("deepseek/deepseek-r1-0528",), fallback_rates=("0.55", "2.19")),
    ModelSpec("qwen", "text", "qwen/qwen-max", "Qwen Max", "mass_text",
              "Alibaba Qwen • Сильный креатив, переводы и работа с текстом", "Q", brand="qwen",
              bonus_ok=True, fallback_rates=("1.60", "6.40")),
    ModelSpec("sonar", "text", "perplexity/sonar-pro", "Perplexity Поиск", "flagship_text",
              "Perplexity Sonar • Поиск актуальных фактов в интернете", "S", brand="perplexity",
              fallback_rates=("3", "15"), request_usd=Decimal("0.014")),
    ModelSpec("gpt4o", "text", "openai/gpt-4o", "GPT-4o", "flagship_text",
              "OpenAI GPT-4o • Универсальный флагман для текстов и аналитики", "GPT", brand="openai",
              reserves=("openai/gpt-4o-2024-11-20",), fallback_rates=("2.50", "10")),
    ModelSpec("o3mini", "text", "openai/o3-mini", "OpenAI o3-mini", "flagship_text",
              "OpenAI Reasoning • Логика и программирование", "o3", brand="openai", fallback_rates=("1.10", "4.40")),
    ModelSpec("gemini_pro", "text", "google/gemini-2.5-pro", "Gemini 2.5 Pro", "flagship_text",
              "Google Gemini Pro • Глубокая аналитика и сложные документы", "GP", brand="google", fallback_rates=("1.25", "10")),
    ModelSpec("grok", "text", "x-ai/grok-3-beta", "Grok 3", "flagship_text",
              "xAI Grok • Дерзкий стиль, тренды и нестандартные идеи", "X", brand="grok", fallback_rates=("3", "15")),
    ModelSpec("claude", "text", "anthropic/claude-sonnet-4.6", "Claude Sonnet 4.6", "flagship_text",
              "Anthropic Claude • Русский язык, код и редактура", "✳", brand="anthropic",
              reserves=("anthropic/claude-sonnet-4.5", "anthropic/claude-sonnet-4"), fallback_rates=("3", "15")),
)

# Photo/video: the specialised media APIs are not listed in the text catalog, so a missing slug never blocks
# a sale and never swaps the model. The price is max(live API price, the fallback below): unverified estimates
# that must be re-checked against real provider invoices before launch (see docs/tasks/SPRINT_5.md).
IMAGE = (
    ModelSpec("flux", "image", "black-forest-labs/flux.1-schnell", "FLUX Schnell", "image",
              "FLUX.1 Schnell • Мгновенные арты, аватарки и концепты", "F", brand="flux", fallback_usd=Decimal("0.018"), legacy_media=True),
    ModelSpec("seedream", "image", "bytedance-seed/seedream-5-0-flash", "Seedream 5.0", "image",
              "ByteDance Seedream • Яркий арт, аниме и стилизованные портреты", "S", brand="bytedance", fallback_usd=Decimal("0.020")),
    ModelSpec("recraft", "image", "recraft/recraft-v3", "Recraft V3 Дизайн", "image",
              "Recraft V3 • Логотипы, иконки и графический дизайн (растровый результат)", "Rc", brand="recraft", fallback_usd=Decimal("0.040")),
    ModelSpec("flux_pro", "image", "black-forest-labs/flux-1.1-pro", "FLUX 1.1 Pro", "image",
              "FLUX Pro • Фотодетализация и кинокадр", "FP", brand="flux", fallback_usd=Decimal("0.050")),
    ModelSpec("gemini_image", "image", "google/gemini-2.5-flash-image", "Nano Banana", "image",
              "Google Gemini Image • Фотореализм и чёткие надписи", "G", brand="google", fallback_usd=Decimal("0.067"), legacy_media=True),
    ModelSpec("gpt_image", "image", "openai/gpt-5-image-mini", "GPT Image", "image",
              "OpenAI GPT Image • Рекламные креативы и обложки", "P", brand="openai", fallback_usd=Decimal("0.080"), legacy_media=True),
)

VIDEO = (
    ModelSpec("wan", "video", "alibaba/wan-2.1", "Wan 2.1 Быстрое", "video",
              "Alibaba Wan • Быстрая генерация роликов и анимация идей", "W", brand="qwen", fallback_usd=Decimal("0.15"), legacy_media=True),
    ModelSpec("kling", "video", "kuaishou/kling-v1.6", "Kling 1.6 Движение", "video",
              "Kling AI • Реалистичная мимика, люди и сложная динамика", "K", brand="kling", fallback_usd=Decimal("0.45")),
    ModelSpec("seedance", "video", "bytedance/seedance-1", "Seedance Reels", "video",
              "ByteDance Seedance • Динамичные клипы для Shorts/Reels", "Sd", brand="bytedance", fallback_usd=Decimal("0.50")),
    ModelSpec("hailuo", "video", "minimax/hailuo-01", "Hailuo Кино", "video",
              "MiniMax Hailuo • Плавные движения камеры, физика и киноатмосфера", "H", brand="camera", fallback_usd=Decimal("0.60"), legacy_media=True),
    ModelSpec("veo", "video", "google/veo-2", "Veo HD Флагман", "video",
              "Google Veo • Фотореализм и кинематографичное качество", "V", brand="google", fallback_usd=Decimal("1.00"), legacy_media=True),
)

FAL_MODEL = "fal-ai/ace-step"
MUSIC = (
    ModelSpec("song", "music", FAL_MODEL, "Песня со словами", "music", "ACE-Step Vocal • Готовый трек с вокалом по стихам или теме", "♪", brand="music", fallback_usd=Decimal("0.05")),
    ModelSpec("beat", "music", FAL_MODEL, "Минус / Бит", "music", "ACE-Step Instrumental • Фоновая музыка и биты для Reels и видео", "♪", brand="music", fallback_usd=Decimal("0.035")),
)

# Photo editor: all four actions go to the same image model with a hidden system prompt.
EDITOR_SPEC = next(spec for spec in IMAGE if spec.key == "gemini_image")  # slot kept from Sprint 4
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
    rates: tuple | None = None   # text: worst-case (USD/input token, USD/output token): cache write / reasoning included
    live_rates: bool = False     # text: rates come from the live API (not the fallback estimate)
    available: bool = True       # False: not sellable right now (never silently replaced by another model)
    extra_usd: Decimal = Decimal(0)   # text: flat per-request fees (search, per-request tariff)
    window: int | None = None    # text: context window in tokens

    @property
    def display(self) -> str:
        """Name shown to users: the real version when a reserve of the same family is serving the slot."""
        if self.model == self.spec.model:
            return self.spec.title
        return f"{self.spec.title} ({self.model.split('/')[-1]})"


def effective_usd(api_usd, fallback_usd):
    """Fixed-price categories never go below the model's fallback: OpenRouter reports 0 for many multimodal image models."""
    api = Decimal(api_usd) if api_usd is not None and Decimal(api_usd) > 0 else Decimal(0)
    return max(api, Decimal(fallback_usd))


def media_state(spec: ModelSpec, media) -> tuple[bool, Decimal]:
    """(sellable, USD floor from the specialised catalog). Photo/video need an entry in the specialised image/video
    list (listing in /models is irrelevant) unless they were sold before Sprint 5; a listed video must support
    5 seconds, and a new video model also needs a computable per-second cost (token-priced ones have no safe bound)."""
    row = (media or {}).get(spec.model)
    if row is None:
        return spec.legacy_media, Decimal(0)
    if row.get("kind") != spec.kind or row.get("ok5") is False:
        return False, Decimal(0)
    usd5 = row.get("usd5")
    if spec.kind == "video" and usd5 is None and not spec.legacy_media:
        return False, Decimal(0)
    return True, Decimal(usd5) if usd5 else Decimal(0)


async def quote(spec: ModelSpec, catalog=None, cbr=None, media=None) -> Quote:
    """Resolve the model against the live OpenRouter catalogs and price it dynamically."""
    if catalog is None:
        catalog = await openrouter_pricing.get_catalog()
    cbr = cbr if cbr is not None else await get_usd_rub()
    if spec.kind == "music":
        usd = effective_usd(None, spec.fallback_usd)
        return Quote(spec, spec.model, usd, fixed_price(usd, cbr, spec.category))
    if spec.kind == "text":
        # Text may fall back to a same-family reserve (shown to the user by name); media models are never swapped.
        model = openrouter_pricing.pick_model(catalog, spec.model, spec.reserves)
        live = openrouter_pricing.ceiling(catalog, model)
        if live:
            inp, out, request, window, search = live
            rates, extra = (inp, out), request + (max(spec.request_usd, search) if spec.request_usd else Decimal(0))
        else:
            rates, extra, window = tuple(_m(x) for x in spec.fallback_rates), spec.request_usd, None
        usd = start_cost_usd(rates) + extra
        available = catalog is None or model in catalog
        return Quote(spec, model, usd, text_price(usd, cbr, spec.category), rates, live is not None, available, extra,
                     window or spec.window)
    if media is None:
        media = await openrouter_pricing.get_media_catalog()
    sellable, floor = media_state(spec, media)
    api_usd = openrouter_pricing.flat_usd(catalog, spec.model) if spec.model in (catalog or {}) else None
    usd = max(effective_usd(api_usd, spec.fallback_usd), floor)
    return Quote(spec, spec.model, usd, fixed_price(usd, cbr, spec.category), available=sellable)


async def storefront() -> list[dict]:
    """Compact, display-only price list embedded in the signed Mini App payload."""
    catalog = await openrouter_pricing.get_catalog()
    media = await openrouter_pricing.get_media_catalog()
    cbr = await get_usd_rub()
    music_on = fal_enabled()
    items = []
    for spec in (*TEXT, *IMAGE, *VIDEO, *MUSIC):
        q = await quote(spec, catalog, cbr, media)
        item = {"key": spec.key, "kind": spec.kind, "name": spec.title, "desc": spec.desc, "glyph": spec.glyph,
                "price": q.credits, "paid_only": spec.paid_only, "bonus_ok": spec.bonus_ok and not spec.paid_only,
                "from": spec.kind == "text", "brand": spec.brand}
        if spec.kind == "music" and not music_on:
            item["soon"] = True
        elif not q.available:
            item["unavailable"] = True
        if spec.kind == "text" and q.model != spec.model:
            item["actual"] = q.model.split("/")[-1]
        items.append(item)
    edit = await quote(EDITOR_SPEC, catalog, cbr, media)
    items.append({"key": "edit", "kind": "edit", "name": "Фоторедактор", "desc": "Фон · HD · стиль · правка по описанию",
                  "glyph": "🪄", "brand": "editor", "price": edit.credits, "paid_only": True, "bonus_ok": False, "from": False,
                  **({} if edit.available else {"unavailable": True})})
    return items


def static_meta() -> dict:
    """Display-only data duplicated into index.html / docs/index.html (checked by tests, rewritten by `--sync-html`)."""
    meta = {}
    for spec in (*TEXT, *IMAGE, *VIDEO, *MUSIC):
        meta[spec.key] = {"k": spec.kind, "n": spec.title, "d": spec.desc, "g": spec.glyph, "b": spec.brand,
                          "p": int(spec.paid_only), "bn": int(spec.bonus_ok and not spec.paid_only)}
    meta["edit"] = {"k": "edit", "n": "Фоторедактор", "d": "Nano Banana Edit • Удаление фона, HD-апскейл, аниме и правка по тексту",
                    "g": "🪄", "b": "editor", "p": 1, "bn": 0}
    return meta


def compact_catalog(items: list[dict]) -> list[list]:
    """[[key, price, flags]] for the signed URL; flags: 1 = soon, 2 = unavailable, optional 4th item = real version of a reserve. Names/icons live in the page."""
    rows = []
    for i in items:
        row = [i["key"], i["price"], int(bool(i.get("soon"))) | (2 if i.get("unavailable") else 0)]
        if i.get("actual"):
            row.append(i["actual"])  # reserve version actually serving the slot
        rows.append(row)
    return rows


META_MARK = ("/*META*/", "/*END*/")


def sync_html(paths=("index.html", "docs/index.html")):
    import json
    import re
    text = json.dumps(static_meta(), ensure_ascii=False, separators=(",", ":"))
    for path in paths:
        html = open(path, encoding="utf-8").read()
        html = re.sub(re.escape(META_MARK[0]) + ".*?" + re.escape(META_MARK[1]), lambda _: META_MARK[0] + text + META_MARK[1], html, flags=re.S)
        open(path, "w", encoding="utf-8", newline="\n").write(html)


if __name__ == "__main__":
    import sys
    if "--sync-html" in sys.argv:
        sync_html()


def price_label(item: dict) -> str:
    """'от 2 🪙' for text, '13 🪙' for fixed-price operations, 'Скоро' for unavailable music."""
    if item.get("soon"):
        return "Скоро"
    if item.get("unavailable"):
        return "Временно недоступна"
    return ("от " if item.get("from") else "") + f"{item['price']} 🪙"
