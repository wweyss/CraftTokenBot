"""OpenRouter gateway: text and image generation through a single entry point (via Xray proxy)."""
import asyncio
import base64
import binascii
import json
import logging
import os
import random
import re
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

import aiohttp

from pricing import MIN_CREDITS

URL = "https://openrouter.ai/api/v1/chat/completions"
HTTP_REFERER = "https://gptstudio.local/"

MISTRAL_MODEL = "mistralai/mistral-nemo"
GPT_OSS_MODEL = "openai/gpt-oss-20b"
CLAUDE_MODEL = "anthropic/claude-sonnet-4.6"
IMAGE_MODEL = "google/gemini-2.5-flash-image"
MAX_IMAGE = 10 * 1024 * 1024
MAX_JSON = 14 * 1024 * 1024
FLAGSHIP_MODELS = {CLAUDE_MODEL, "openai/gpt-4o", "google/gemini-2.5-pro"}
# Reserve (and minimum price) for one text request, in credits; see pricing.MIN_CREDITS.
IMAGE_PRICE_CT = 10  # flat image price (paid_credits only)
MODEL_ALIASES = {
    "mistral-nemo": MISTRAL_MODEL,
    "gpt-oss-20b": GPT_OSS_MODEL,
    "claude": CLAUDE_MODEL,
    "claude-sonnet": CLAUDE_MODEL,
    "claude-sonnet-4.6": CLAUDE_MODEL,
    "gpt-4o": "openai/gpt-4o",
    "gemini-2.5-pro": "google/gemini-2.5-pro",
    "deepseek-chat": "deepseek/deepseek-chat",
}
MODEL_NAMES = {
    MISTRAL_MODEL: "Mistral Nemo",
    GPT_OSS_MODEL: "GPT-OSS-20B",
    CLAUDE_MODEL: "Claude Sonnet 4.6",
    "openai/gpt-4o": "GPT-4o",
    "google/gemini-2.5-pro": "Gemini 2.5 Pro",
    "deepseek/deepseek-chat": "DeepSeek V3",
    IMAGE_MODEL: "Gemini 2.5 Flash Image",
}
MODEL_PATTERN = r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+"


def model_id(value: str) -> str:
    """Translate short IDs to OpenRouter IDs; retain explicit variants."""
    base, sep, variant = value.strip().partition(":")
    if base.lower() in {"claude-3.7-sonnet", "anthropic/claude-3.7-sonnet"}:
        raise ValueError("Claude 3.7 Sonnet is unavailable on OpenRouter; choose anthropic/claude-sonnet-4.6 explicitly")
    normalized = MODEL_ALIASES.get(base.lower(), base) + (sep + variant if sep else "")
    if not re.fullmatch(MODEL_PATTERN, normalized) or len(normalized) > 150:
        raise ValueError("OPENROUTER_MODEL must be an explicit OpenRouter model ID or supported alias")
    return normalized


class AIError(Exception):
    """A safe, user-facing error; never include credentials or raw API body."""


class TransientError(AIError):
    """Temporary upstream failure (429/5xx/network); safe to retry."""


@dataclass(frozen=True)
class AIConfig:
    api_key: str = field(repr=False)
    model: str
    providers: tuple[str, ...] = ()
    image_model: str = IMAGE_MODEL

    def routes(self):
        """Model slots offered to every user (slot names are stored in the DB)."""
        return {
            "primary": self,
            "gpt": replace(self, model=GPT_OSS_MODEL),
            "claude": replace(self, model=CLAUDE_MODEL),
        }

    def category(self) -> str:
        return "flagship_text" if model_id(self.model).split(":", 1)[0] in FLAGSHIP_MODELS else "mass_text"

    def paid_only(self) -> bool:
        """Flagship models cannot be paid with bonus_credits."""
        return self.category() == "flagship_text"

    def price(self) -> int:
        """Minimum credits for a text request; this amount is reserved before the call."""
        return MIN_CREDITS[self.category()]

    @classmethod
    def from_env(cls):
        key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not key:
            return None
        model = model_id(os.getenv("OPENROUTER_MODEL", "").strip() or MISTRAL_MODEL)
        providers = tuple(x.strip() for x in os.getenv("OPENROUTER_PROVIDERS", "").split(",") if x.strip())
        image_model = os.getenv("OPENROUTER_IMAGE_MODEL", "").strip() or IMAGE_MODEL
        if not re.fullmatch(MODEL_PATTERN, image_model):
            raise ValueError("OPENROUTER_IMAGE_MODEL must be an explicit OpenRouter model ID")
        return cls(key, model, providers, image_model)


def proxy_url() -> str | None:
    """Xray tunnel address (e.g. http://xray-client:1081) from HTTPS_PROXY, if set."""
    value = (os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or "").strip()
    if not value:
        return None
    if urlsplit(value).scheme not in ("http", "https"):
        raise ValueError("HTTPS_PROXY must be an http(s):// URL")
    return value


def request_body(config: AIConfig, mode: str, context: list[dict], prompt: str):
    identity = (
        "Ты универсальный текстовый AI-ассистент в Telegram-сервисе GPT Studio. "
        "GPT Studio — название сервиса, а не конкретной модели или разработчика нейросети. "
        "Помогай с вопросами, текстами, идеями, переводом и объяснениями. "
        "Не утверждай, что можешь выполнять внешние действия, создавать файлы, "
        "генерировать изображения или пользоваться инструментами, которых у тебя нет. "
        "Отвечай на языке пользователя. "
    )
    instruction = (
        identity + "Отвечай ясно, кратко и по существу."
        if mode == "fast" else
        identity + "Предлагай оригинальные идеи и варианты, когда это полезно."
    )
    model = model_id(config.model)
    body = {
        "model": model,
        "messages": [{"role": "system", "content": instruction}, *context, {"role": "user", "content": prompt}],
        "max_tokens": 1000,
        "stream": False,
        "usage": {"include": True},  # ask OpenRouter for the real usage.cost
    }
    if config.providers:
        body["provider"] = {"only": list(config.providers), "allow_fallbacks": False}
    if model.split(":", 1)[0] == GPT_OSS_MODEL:
        body["reasoning"] = {"effort": "low"}
    return body


RETRY_STATUSES = {429, 500, 502, 503, 504}


async def with_retry(call, *, attempts=3, base_delay=1.0, max_delay=8.0):
    """Retry only TransientError with exponential backoff plus jitter."""
    for attempt in range(attempts):
        try:
            return await call()
        except TransientError:
            if attempt == attempts - 1:
                raise
            delay = min(max_delay, base_delay * 2 ** attempt)
            await asyncio.sleep(delay + random.uniform(0, delay / 2))


def client_session(total):
    # trust_env=False: no implicit env proxies; the Xray proxy is passed explicitly per request.
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=total, connect=10), trust_env=False)


def headers(config: AIConfig):
    return {"Authorization": f"Bearer {config.api_key}", "HTTP-Referer": HTTP_REFERER}


@dataclass(frozen=True)
class TextResult:
    text: str
    usage: dict


async def generate(config: AIConfig, mode: str, context: list[dict], prompt: str) -> str:
    return (await generate_with_usage(config, mode, context, prompt)).text


async def generate_with_usage(config: AIConfig, mode: str, context: list[dict], prompt: str) -> TextResult:
    return await with_retry(lambda: _generate_once(config, mode, context, prompt))


async def _generate_once(config: AIConfig, mode: str, context: list[dict], prompt: str) -> TextResult:
    try:
        async with client_session(60) as session:
            async with session.post(
                URL,
                proxy=proxy_url(),
                headers=headers(config),
                json=request_body(config, mode, context, prompt),
                allow_redirects=False,
            ) as response:
                if response.status in RETRY_STATUSES:
                    raise TransientError("GPTStudio временно перегружен. Попробуй позже.")
                if response.status in (401, 402, 403):
                    raise AIError("AI GPTStudio временно недоступен. Попробуй позже.")
                if response.status != 200:
                    raise AIError("Выбранная модель недоступна. Попробуй позже.")
                data = await response.json()
                choice = data["choices"][0]
                if data.get("error") or choice.get("error") or choice.get("finish_reason") == "error":
                    raise AIError("GPTStudio не смог выполнить запрос. Попробуй позже.")
                result = choice["message"]["content"]
                if not isinstance(result, str) or not result.strip():
                    raise AIError("Модель вернула пустой ответ.")
                usage = data.get("usage")
                return TextResult(result.strip(), usage if isinstance(usage, dict) else {})
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError("Не удалось получить ответ от AI. Попробуй позже.") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise AIError("Не удалось получить ответ от AI. Попробуй позже.") from None


@dataclass(frozen=True)
class ImageResult:
    data: bytes
    filename: str = "gpt-studio.png"


def image_request_body(config: AIConfig, prompt: str, ratio: str = "1:1"):
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1000:
        raise AIError("Описание должно содержать от 1 до 1000 символов.")
    if ratio not in ("1:1", "16:9", "9:16"):
        raise AIError("Неподдерживаемый формат изображения.")
    image_only = config.image_model.startswith(("black-forest-labs/", "sourceful/"))
    return {
        "model": config.image_model,
        "messages": [{"role": "user", "content": prompt.strip()}],
        "modalities": ["image"] if image_only else ["image", "text"],
        "image_config": {"aspect_ratio": ratio},
        "stream": False,
    }


def parse_image(payload) -> ImageResult:
    fail = "Сервис не вернул изображение. Попробуй позже."
    try:
        if payload.get("error"):
            raise AIError(fail)
        url = payload["choices"][0]["message"]["images"][0]["image_url"]["url"]
    except (AttributeError, KeyError, IndexError, TypeError):
        raise AIError(fail) from None
    if not isinstance(url, str) or not url.startswith("data:image/") or ";base64," not in url:
        raise AIError(fail)
    raw = url.split(";base64,", 1)[1]
    if len(raw) > MAX_IMAGE * 4 // 3 + 8:
        raise AIError("Изображение слишком большое.")
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error):
        raise AIError("Некорректный формат изображения.") from None
    if not data or len(data) > MAX_IMAGE:
        raise AIError("Некорректный размер изображения.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ImageResult(data)
    if data.startswith(b"\xff\xd8\xff"):
        return ImageResult(data, "gpt-studio.jpg")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ImageResult(data, "gpt-studio.webp")
    raise AIError("Сервис вернул неподдерживаемый формат изображения.")


async def generate_image(config: AIConfig, prompt: str, ratio: str = "1:1") -> ImageResult:
    body = image_request_body(config, prompt, ratio)
    return await with_retry(lambda: _image_once(config, body), attempts=2)


async def _image_once(config: AIConfig, body) -> ImageResult:
    try:
        async with client_session(120) as session:
            async with session.post(
                URL, proxy=proxy_url(), headers=headers(config), json=body, allow_redirects=False,
            ) as response:
                if response.status in RETRY_STATUSES:
                    raise TransientError("GPTStudio временно перегружен. Попробуй позже.")
                if response.status != 200:
                    logging.getLogger(__name__).warning("image upstream HTTP %s", response.status)
                    raise AIError("GPTStudio не смог создать изображение. Попробуй позже.")
                content = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    content.extend(chunk)
                    if len(content) > MAX_JSON:
                        raise AIError("Ответ сервиса слишком большой.")
                return parse_image(json.loads(content))
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError("Не удалось создать изображение. Попробуй позже.") from None
    except (ValueError, TypeError):
        raise AIError("GPTStudio не смог создать изображение. Попробуй позже.") from None
