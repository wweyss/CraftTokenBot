"""One explicitly enabled, single-image FLUX trial via GetAPI."""
import base64
import binascii
import ipaddress
import json
import logging
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import aiohttp

from ai_provider import AIConfig, AIError, TransientError, with_retry

URL = "https://api.getapi.ru/v1/images/generations"
MODEL = "flux-3-image-klein"
PROVIDER = "black-forest-labs"
MAX_IMAGE = 10 * 1024 * 1024
MAX_JSON = 14 * 1024 * 1024


@dataclass(frozen=True)
class ImageConfig:
    key: str = field(repr=False)
    testers: frozenset[int]
    retry_once: bool = False

    @classmethod
    def from_env(cls, text_config: AIConfig | None):
        key = os.getenv("GETAPI_IMAGE_API_KEY", "").strip()
        if not key:
            return None
        if not text_config or not text_config.trial or key in (text_config.api_key, os.getenv("GETAPI_API_KEY", "").strip()):
            raise ValueError("Image trial requires trial mode and its own limited GetAPI key")
        return cls(key, text_config.testers, os.getenv("GETAPI_IMAGE_RETRY_ONCE", "0") == "1")


@dataclass(frozen=True)
class ImageResult:
    data: bytes | None = None
    url: str | None = None
    filename: str = "gpt-studio.png"


def request_body(prompt: str):
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1000:
        raise AIError("Описание должно содержать от 1 до 1000 символов.")
    return {
        "model": MODEL,
        "prompt": prompt.strip(),
        "resolution": "768",
        "aspect_ratio": "1:1",
        "n": 1,
        "provider": {"only": [PROVIDER], "allow_fallbacks": False},
    }


def parse_result(payload):
    if not isinstance(payload, dict) or payload.get("error"):
        raise AIError("Сервис не вернул одно готовое изображение. Попробуй позже.")
    items = payload.get("data")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise AIError("Сервис не вернул одно готовое изображение. Попробуй позже.")
    item = items[0]
    raw = item.get("b64_json")
    if isinstance(raw, str) and raw:
        if len(raw) > (MAX_IMAGE * 4 // 3 + 8):
            raise AIError("Изображение слишком большое для теста.")
        try:
            data = base64.b64decode(raw, validate=True)
        except (ValueError, binascii.Error):
            raise AIError("Некорректный формат изображения.") from None
        if not data or len(data) > MAX_IMAGE:
            raise AIError("Некорректный размер изображения.")
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ImageResult(data=data)
        if data.startswith(b"\xff\xd8\xff"):
            return ImageResult(data=data, filename="gpt-studio.jpg")
        raise AIError("Сервис вернул неподдерживаемый формат изображения.")
    url = item.get("url")
    if isinstance(url, str) and len(url) <= 4096:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        # Telegram fetches the HTTPS URL; do not fetch arbitrary URLs on our server.
        if parsed.scheme == "https" and host and "." in host and not parsed.username and not parsed.password and parsed.port in (None, 443) and not host.endswith((".local", ".internal", ".localhost")):
            try:
                ipaddress.ip_address(host)
            except ValueError:
                return ImageResult(url=url)  # a DNS name, not a literal IP
    raise AIError("Сервис не вернул доступное изображение. Попробуй позже.")


async def generate_image(config: ImageConfig, prompt: str):
    body = request_body(prompt)
    # Retry only 429/503 (rejected before generation, so not billed); never retry timeouts.
    return await with_retry(lambda: _generate_once(config, body), attempts=3)


async def _generate_once(config: ImageConfig, body):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120, connect=10), trust_env=False) as session:
            async with session.post(URL, headers={"Authorization": f"Bearer {config.key}"}, json=body, allow_redirects=False) as response:
                if response.status != 200:
                    message = await error_details(response)
                    raise (TransientError if response.status in (429, 503) else AIError)(message)
                content = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    content.extend(chunk)
                    if len(content) > MAX_JSON:
                        raise AIError("Ответ сервиса слишком большой.")
                return parse_result(json.loads(content))
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise AIError("GPTStudio не смог создать изображение. Попробуй позже.") from None


async def error_details(response):
    """Expose safe diagnostics only, not raw responses, credentials or prompts."""
    status = response.status
    hints = {
        400: "Запрос или цена маршрута отклонены.",
        401: "API-ключ не принят.",
        402: "Недостаточный баланс или лимит расходов.",
        403: "Нет доступа к модели или методу.",
        404: "Модель или API-метод не найдены.",
        429: "Ограничение частоты или квоты.",
        503: "Модель или провайдер недоступны.",
    }
    code, request_id, category = "", "", ""
    try:
        data = json.loads(await response.content.read(16384))
        error = data.get("error", {})
        raw_code = str(error.get("code", ""))
        known = {"model_price_error", "upstream_error", "model_not_found", "provider_routing", "bad_response_body", "invalid_request_error", "insufficient_quota", "rate_limit_exceeded", "invalid_api_key", "insufficient_balance"}
        if raw_code in known or raw_code in {str(i) for i in range(400, 600)}:
            code = raw_code
        msg = str(error.get("message", ""))
        lower = msg.lower()
        for marker, label in (("no compatible priced endpoint", "нет совместимого тарифа"), ("no available endpoints", "нет доступного исполнителя"), ("configured_price", "не удалось определить цену"), ("reserve", "ошибка резерва"), ("insufficient", "недостаточный лимит или баланс"), ("invalid token", "ключ не принят"), ("resolution", "параметр разрешения")):
            if marker in lower:
                category = label
                break
        match = re.search(r"request id:\s*([0-9]{10,30}[A-Za-z0-9_-]{0,30})\b", msg, re.I)
        if match:
            request_id = match.group(1)
    except (ValueError, TypeError, AttributeError, aiohttp.ClientError, TimeoutError):
        pass
    details = f"HTTP {status}" + (f" · {code}" if code else "") + (f" · {category}" if category else "")
    # Diagnostics go to the server log only; users see a neutral GPTStudio message.
    logging.getLogger(__name__).warning("image upstream error: %s request_id=%s", details, request_id or "-")
    return "GPTStudio не смог создать изображение. Попробуй позже." + (f"\nКод запроса: {request_id}" if request_id else "")
