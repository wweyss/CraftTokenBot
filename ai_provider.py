"""OpenRouter gateway: text and image generation through a single entry point (via Xray proxy)."""
import asyncio
import base64
import binascii
import io
import json
import logging
import os
import random
import re
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

import aiohttp

URL = "https://openrouter.ai/api/v1/chat/completions"
VIDEO_URL = "https://openrouter.ai/api/v1/videos"
HTTP_REFERER = "https://gptstudio.local/"

MAX_IMAGE = 10 * 1024 * 1024
MAX_TOKENS_CEILING = 10000
MAX_JSON = 14 * 1024 * 1024
MAX_VIDEO = 49 * 1024 * 1024  # Telegram bots may upload up to 50 MB
# Families that can return a chain of thought (OpenRouter `reasoning`): DeepSeek, Claude Sonnet/Opus, OpenAI o-series / GPT-5, Gemini Pro, Qwen3.
REASONING_MODELS = re.compile(r"^(deepseek/|anthropic/claude-(sonnet|opus)|openai/(o\d|gpt-5)|google/gemini-[\d.]+-pro|qwen/qwen3)")
MODEL_PATTERN = r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+"


def model_id(value: str) -> str:
    """Validate an explicit OpenRouter model ID."""
    value = (value or "").strip()
    if not re.fullmatch(MODEL_PATTERN, value) or len(value) > 150:
        raise ValueError("Model must be an explicit OpenRouter model ID")
    return value


class AIError(Exception):
    """A safe, user-facing error; never include credentials or raw API body."""


class TransientError(AIError):
    """Temporary upstream failure (429/5xx/network); safe to retry."""


class UnknownOutcome(AIError):
    """A paid request may or may not have been accepted (network break / timeout / 5xx after the POST was sent).
    It must NOT be re-sent and must NOT be refunded blindly: the caller reconciles (poll the saved request id, or wait)."""


@dataclass(frozen=True)
class AIConfig:
    api_key: str = field(repr=False)
    providers: tuple[str, ...] = ()

    @classmethod
    def from_env(cls):
        key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not key:
            return None
        providers = tuple(x.strip() for x in os.getenv("OPENROUTER_PROVIDERS", "").split(",") if x.strip())
        return cls(key, providers)


def proxy_url() -> str | None:
    """Xray tunnel address (e.g. http://xray-client:1081) from HTTPS_PROXY, if set."""
    value = (os.getenv("HTTPS_PROXY") or os.getenv("https_proxy") or "").strip()
    if not value:
        return None
    if urlsplit(value).scheme not in ("http", "https"):
        raise ValueError("HTTPS_PROXY must be an http(s):// URL")
    return value


def supports_reasoning(model: str) -> bool:
    return bool(REASONING_MODELS.match(model_id(model)))


def user_content(prompt: str, images=None):
    """The last user turn: plain text, or text + photos (OpenRouter multimodal parts) for vision models."""
    if not images:
        return prompt
    parts = [{"type": "text", "text": prompt}]
    for data, mime in images:
        if not data or len(data) > MAX_IMAGE or mime not in ("image/jpeg", "image/png", "image/webp"):
            raise AIError("Фото слишком большое или в неподдерживаемом формате.")
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64," + base64.b64encode(data).decode()}})
    return parts


def close_markdown(text: str) -> str:
    """Close a code block that a cut-off answer left open, so the rest of the page is not swallowed by an unfinished fence."""
    fences = len(re.findall(r"^[ \t]*```", text, re.M))
    return text + ("\n```" if fences % 2 else "")


def request_body(config: AIConfig, model: str, mode: str, context: list[dict], prompt: str, *, system: str | None = None, max_tokens: int = 1000, model_name: str | None = None, reasoning: bool = False, images=None):
    own = (f"Сейчас ты отвечаешь как модель «{model_name}». Если спросят, какая ты модель, назови это название. " if model_name else "")
    identity = (
        "Ты универсальный текстовый AI-ассистент в Telegram-сервисе GPT Studio. "
        "GPT Studio — название сервиса, а не конкретной модели или разработчика нейросети. "
        "Помогай с вопросами, текстами, идеями, переводом и объяснениями. "
        "Не утверждай, что можешь выполнять внешние действия, создавать файлы, "
        "генерировать изображения или пользоваться инструментами, которых у тебя нет. "
        "Отвечай на языке пользователя. "
        + own
    )
    instruction = (
        identity + "Отвечай ясно, кратко и по существу."
        if mode == "fast" else
        identity + "Предлагай оригинальные идеи и варианты, когда это полезно."
    )
    model = model_id(model)
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system or instruction}, *context, {"role": "user", "content": user_content(prompt, images)}],
        "max_tokens": max(1, min(int(max_tokens), MAX_TOKENS_CEILING)),  # hard ceiling: never ask for more than this
        "stream": False,
        "usage": {"include": True},  # ask OpenRouter for the real usage.cost
    }
    if reasoning and supports_reasoning(model):
        body["reasoning"] = {"effort": "low"}  # visible chain of thought; its tokens count inside max_tokens and the real usage.cost
    if config.providers:
        body["provider"] = {"only": list(config.providers), "allow_fallbacks": False}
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
    reasoning: str = ""
    finish_reason: str = ""


def extract_reasoning(message) -> str:
    """Chain of thought from an OpenRouter message: `reasoning` text, else the text parts of `reasoning_details`."""
    if not isinstance(message, dict):
        return ""
    text = message.get("reasoning")
    if not isinstance(text, str) or not text.strip():
        parts = []
        for item in message.get("reasoning_details") or []:
            if isinstance(item, dict):
                value = item.get("text") or item.get("summary")
                if isinstance(value, str) and value.strip():
                    parts.append(value.strip())
        text = "\n\n".join(parts)
    return text.strip()[:20000]


async def generate_with_usage(config: AIConfig, model: str, mode: str, context: list[dict], prompt: str, **options) -> TextResult:
    return await with_retry(lambda: _generate_once(config, model, mode, context, prompt, **options))


async def _generate_once(config: AIConfig, model: str, mode: str, context: list[dict], prompt: str, **options) -> TextResult:
    try:
        async with client_session(60) as session:
            async with session.post(
                URL,
                proxy=proxy_url(),
                headers=headers(config),
                json=request_body(config, model, mode, context, prompt, **options),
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
                return TextResult(result.strip(), usage if isinstance(usage, dict) else {}, extract_reasoning(choice["message"]),
                                  str(choice.get("finish_reason") or ""))
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError("Не удалось получить ответ от AI. Попробуй позже.") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise AIError("Не удалось получить ответ от AI. Попробуй позже.") from None


@dataclass(frozen=True)
class ImageResult:
    data: bytes
    filename: str = "gpt-studio.png"


IMAGE_RATIOS = ("auto", "1:1", "4:5", "3:4", "4:3", "16:9", "9:16")


REF_MAX_SIDE = 1536
REF_QUALITY = 88


def compress_reference(data: bytes, mime: str):
    """Reference photo -> (bytes, mime) normalized for the request: EXIF orientation applied, long side <= 1536 px,
    JPEG q88 (WEBP q88 when the picture has transparency). Three heavy photos then stay far below the request size limit."""
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            image.load()
        image.thumbnail((REF_MAX_SIDE, REF_MAX_SIDE), Image.LANCZOS)
        out = io.BytesIO()
        if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
            image.convert("RGBA").save(out, "WEBP", quality=REF_QUALITY)
            return out.getvalue(), "image/webp"
        image.convert("RGB").save(out, "JPEG", quality=REF_QUALITY, optimize=True)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return data, mime  # undecodable here: sent as is, the provider decides (the type was already checked by magic bytes)


def image_request_body(model: str, prompt: str, ratio: str = "1:1", refs=None):
    """Text-to-image; with `refs` ([(bytes, mime), ...], 1..4) the photos are sent as reference images (image-to-image).
    ratio "auto" sends no aspect_ratio: the model decides (or follows the reference)."""
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1000:
        raise AIError("Описание должно содержать от 1 до 1000 символов.")
    if ratio not in IMAGE_RATIOS:
        raise AIError("Неподдерживаемый формат изображения.")
    image_only = model.startswith(("black-forest-labs/", "sourceful/"))
    content = prompt.strip()
    if refs:
        if len(refs) > MAX_REF_IMAGES:
            raise AIError("Можно прикрепить не больше 4 фото.")
        content = [{"type": "text", "text": content}]
        for image, kind in refs:
            if not image or len(image) > MAX_IMAGE:
                raise AIError("Фото слишком большое или пустое (до 10 МБ).")
            if kind not in ("image/jpeg", "image/png", "image/webp"):
                raise AIError("Поддерживаются фото JPG, PNG и WEBP.")
            image, kind = compress_reference(image, kind)
            content.append({"type": "image_url", "image_url": {"url": f"data:{kind};base64," + base64.b64encode(image).decode()}})
    body = {
        "model": model_id(model),
        "messages": [{"role": "user", "content": content}],
        # image-only models (FLUX, Sourceful) reject a text modality; the rest always get image+text
        "modalities": ["image"] if image_only else ["image", "text"],
        "stream": False,
    }
    if ratio != "auto":
        body["image_config"] = {"aspect_ratio": ratio}
    return body


def _provider_error(payload) -> AIError:
    """The provider's own reason (error.message + metadata) goes to `raw` for the classifier and admin logs."""
    error = payload.get("error")
    parts = []
    if isinstance(error, dict):
        parts.append(str(error.get("message") or ""))
        meta = error.get("metadata")
        if isinstance(meta, dict):
            parts.append(str(meta.get("raw") or meta.get("reason") or ""))
    elif isinstance(error, str):
        parts.append(error)
    raw = " | ".join(p for p in parts if p)[:400] or "provider error"
    exc = AIError("Сервис не вернул изображение. Попробуй позже.")
    exc.raw = raw
    return exc


def _image_ref(payload):
    """The image reference from an OpenRouter reply: a data URL or an https URL."""
    fail = AIError("Сервис не вернул изображение. Попробуй позже.")
    try:
        if payload.get("error"):
            raise _provider_error(payload)
        url = payload["choices"][0]["message"]["images"][0]["image_url"]["url"]
    except (AttributeError, KeyError, IndexError, TypeError):
        raise fail from None
    if not isinstance(url, str):
        raise fail
    return url


def _image_from_bytes(data: bytes) -> ImageResult:
    if not data or len(data) > MAX_IMAGE:
        raise AIError("Некорректный размер изображения.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ImageResult(data)
    if data.startswith(b"\xff\xd8\xff"):
        return ImageResult(data, "gpt-studio.jpg")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ImageResult(data, "gpt-studio.webp")
    raise AIError("Сервис вернул неподдерживаемый формат изображения.")


def _image_from_data_url(url: str) -> ImageResult:
    if not url.startswith("data:image/") or ";base64," not in url:
        raise AIError("Сервис не вернул изображение. Попробуй позже.")
    raw = url.split(";base64,", 1)[1]
    if len(raw) > MAX_IMAGE * 4 // 3 + 8:
        raise AIError("Изображение слишком большое.")
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error):
        raise AIError("Некорректный формат изображения.") from None
    return _image_from_bytes(data)


def parse_image(payload) -> ImageResult:
    """Inline (data URL) images only; an https reply is fetched by _image_once."""
    return _image_from_data_url(_image_ref(payload))


async def _download_image(session, url: str) -> ImageResult:
    if not url.startswith("https://"):
        raise AIError("Сервис не вернул изображение. Попробуй позже.")
    async with session.get(url, proxy=proxy_url(), allow_redirects=False) as r:
        if r.status != 200:
            raise AIError("Сервис не вернул изображение. Попробуй позже.")
        data = bytearray()
        async for chunk in r.content.iter_chunked(65536):
            data.extend(chunk)
            if len(data) > MAX_IMAGE:
                raise AIError("Изображение слишком большое.")
    return _image_from_bytes(bytes(data))


async def generate_image(config: AIConfig, model: str, prompt: str, ratio: str = "1:1", refs=None) -> ImageResult:
    body = image_request_body(model, prompt, ratio, refs)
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
                ref = _image_ref(json.loads(content))
                if ref.startswith("https://"):
                    return await _download_image(session, ref)
                return _image_from_data_url(ref)
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError("Не удалось создать изображение. Попробуй позже.") from None
    except (ValueError, TypeError):
        raise AIError("GPTStudio не смог создать изображение. Попробуй позже.") from None


MAX_EDIT_IMAGES = 2   # photo editor
MAX_REF_IMAGES = 4    # image generation: reference photos


def sniff_image_mime(data: bytes) -> str | None:
    """Real image type from magic bytes (never trust a client-declared type)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def edit_request_body(model: str, instruction: str, images, mime: str = "image/jpeg"):
    """Photo editor: hidden system prompt + 1 or 2 user photos as data URLs. `images` is bytes or [(bytes, mime), ...]."""
    if isinstance(images, (bytes, bytearray)):
        images = [(bytes(images), mime)]
    if not 1 <= len(images) <= MAX_EDIT_IMAGES:
        raise AIError("Нужно 1 или 2 фото.")
    content = [{"type": "text", "text": instruction}]
    for image, kind in images:
        if not image or len(image) > MAX_IMAGE:
            raise AIError("Фото слишком большое или пустое (до 10 МБ).")
        if kind not in ("image/jpeg", "image/png", "image/webp"):
            raise AIError("Поддерживаются фото JPG, PNG и WEBP.")
        content.append({"type": "image_url", "image_url": {"url": f"data:{kind};base64," + base64.b64encode(image).decode()}})
    return {
        "model": model_id(model),
        "messages": [{"role": "user", "content": content}],
        "modalities": ["image", "text"],
        "stream": False,
    }


async def edit_image(config: AIConfig, model: str, instruction: str, image, mime: str = "image/jpeg") -> ImageResult:
    body = edit_request_body(model, instruction, image, mime)
    return await with_retry(lambda: _image_once(config, body), attempts=2)


# ---------------------------------------------------------------- video

@dataclass(frozen=True)
class VideoResult:
    data: bytes
    api_usd: Decimal | None = None   # real cost if the provider reports it
    filename: str = "gpt-studio.mp4"


class VideoUnsupported(AIError):
    """The provider has no video endpoint / model for us: refund and tell the user."""


def video_request_body(model: str, prompt: str, duration: int = 5, resolution: str = "", first_frame=None):
    """Economy defaults: short clip, low resolution, no audio: exactly what the credit price was computed for."""
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1000:
        raise AIError("Описание должно содержать от 1 до 1000 символов.")
    body = {"model": model_id(model), "prompt": prompt.strip(), "duration": int(duration), "generate_audio": False}
    if resolution in ("480p", "720p", "768p"):
        body["resolution"] = resolution
    if first_frame:  # image-to-video: (bytes, mime) of the start frame; without it the clip is text-to-video
        data, mime = first_frame
        url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
        body["frame_images"] = [{"type": "image_url", "image_url": {"url": url}, "frame_type": "first_frame"}]
    return body


def _video_url(payload) -> str | None:
    for key in ("unsigned_urls", "urls"):
        urls = payload.get(key)
        if isinstance(urls, list) and urls and isinstance(urls[0], str):
            return urls[0]
    for key in ("video_url", "url"):
        if isinstance(payload.get(key), str):
            return payload[key]
    return None


def _usd(payload) -> Decimal | None:
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    for value in (usage.get("cost"), payload.get("cost")):
        if isinstance(value, (int, float, str)) and not isinstance(value, bool):
            try:
                number = Decimal(str(value))
            except ArithmeticError:
                continue
            if number > 0:
                return number
    return None


async def generate_video(config: AIConfig, prompt: str, model: str, duration: int = 5, resolution: str = "", first_frame=None, *,
                         poll_interval: float = 5.0, max_wait: float = 420.0, on_request=None, resume=None) -> VideoResult:
    """POST /api/v1/videos, poll until completed, download the MP4.
    on_request(job_id) is awaited as soon as the provider accepted the job (persist it); resume=<job_id> skips the POST and keeps
    polling that job. After a POST whose outcome is unknown (network break, timeout, 502/504) the request is NEVER re-sent: UnknownOutcome."""
    body = video_request_body(model, prompt, duration, resolution, first_frame) if resume is None else None
    log = logging.getLogger(__name__)
    try:
        async with client_session(max_wait + 120) as session:
            if resume is not None:
                if not re.fullmatch(r"[A-Za-z0-9_.:-]+", str(resume)):
                    raise AIError("GPTStudio не смог создать видео. Попробуй позже.")
                job = {"id": str(resume)}
            else:
                try:
                    async with session.post(VIDEO_URL, proxy=proxy_url(), headers=headers(config), json=body,
                                            allow_redirects=False) as response:
                        if response.status in (400, 404, 405, 410, 501):
                            log.warning("video endpoint unsupported: HTTP %s", response.status)
                            raise VideoUnsupported("Видео-генерация сейчас недоступна у провайдера.")
                        if response.status in (429, 503):
                            raise TransientError("GPTStudio временно перегружен. Попробуй позже.")  # refused: safe to retry
                        if response.status in RETRY_STATUSES:
                            raise UnknownOutcome("GPTStudio не подтвердил запуск видео.")
                        if response.status not in (200, 201, 202):
                            raise AIError("GPTStudio не смог создать видео. Попробуй позже.")
                        job = await response.json()
                except aiohttp.ClientConnectorError:
                    raise TransientError("Не удалось создать видео. Попробуй позже.") from None  # never connected: nothing was sent
                except (aiohttp.ClientError, TimeoutError):
                    raise UnknownOutcome("GPTStudio не подтвердил запуск видео.") from None
            job_id = job.get("id") if isinstance(job, dict) else None
            poll_url = job.get("polling_url") if isinstance(job, dict) else None
            if not isinstance(poll_url, str) and isinstance(job_id, str) and re.fullmatch(r"[A-Za-z0-9_.:-]+", job_id):
                poll_url = f"{VIDEO_URL}/{job_id}"
            if not isinstance(poll_url, str) or not poll_url.startswith("https://openrouter.ai/"):
                raise AIError("GPTStudio не смог создать видео. Попробуй позже.")
            if resume is None and on_request is not None and isinstance(job_id, str):
                await on_request(job_id)
            waited = 0.0
            status = {"status": "pending"} if resume is not None else job
            while True:
                state = str(status.get("status", "")).lower()
                if state in ("completed", "succeeded", "success"):
                    break
                if state in ("failed", "error", "cancelled", "canceled", "expired"):
                    raise AIError("Не удалось создать видео. Попробуй позже.")
                if waited >= max_wait:
                    raise AIError("Видео не успело создаться. Попробуй позже.")
                await asyncio.sleep(poll_interval)
                waited += poll_interval
                async with session.get(poll_url, proxy=proxy_url(), headers=headers(config), allow_redirects=False) as r:
                    if r.status in RETRY_STATUSES:
                        continue
                    if r.status != 200:
                        raise AIError("GPTStudio не смог создать видео. Попробуй позже.")
                    status = await r.json()
            url = _video_url(status)
            if not url or not url.startswith("https://"):
                raise AIError("Сервис не вернул видео. Попробуй позже.")
            same_host = urlsplit(url).hostname == "openrouter.ai"
            async with session.get(url, proxy=proxy_url(), headers=headers(config) if same_host else None,
                                   allow_redirects=False) as r:
                if r.status != 200:
                    raise AIError("Сервис не вернул видео. Попробуй позже.")
                data = bytearray()
                async for chunk in r.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > MAX_VIDEO:
                        raise AIError("Видео слишком большое для отправки.")
            if not data:
                raise AIError("Сервис вернул пустое видео.")
            return VideoResult(bytes(data), _usd(status))
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError("Не удалось создать видео. Попробуй позже.") from None
    except (ValueError, TypeError, AttributeError):
        raise AIError("GPTStudio не смог создать видео. Попробуй позже.") from None
