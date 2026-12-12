"""Optional music generation through fal.ai (fal-ai/ace-step). Enabled only when FAL_KEY is set."""
import logging
import os
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlsplit

import aiohttp

from ai_provider import AIError, TransientError, proxy_url, with_retry

FAL_URL = "https://fal.run/fal-ai/ace-step"
MAX_AUDIO = 49 * 1024 * 1024
DURATION = 60  # seconds


@dataclass(frozen=True)
class MusicResult:
    data: bytes
    filename: str = "gpt-studio.mp3"
    api_usd: Decimal | None = None


def enabled() -> bool:
    return bool(os.getenv("FAL_KEY", "").strip())


def music_request_body(mode: str, prompt: str, lyrics: str = ""):
    """mode 'song': style tags + lyrics; mode 'beat': instrumental from style tags."""
    if mode not in ("song", "beat"):
        raise AIError("Неизвестный тип музыки.")
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 500:
        raise AIError("Опиши стиль музыки (1–500 символов).")
    if mode == "song":
        lyrics = (lyrics or prompt).strip()
        if not 1 <= len(lyrics) <= 2000:
            raise AIError("Текст песни должен содержать от 1 до 2000 символов.")
        return {"tags": prompt.strip(), "lyrics": lyrics, "duration": DURATION}
    return {"tags": prompt.strip() + ", instrumental", "lyrics": "[instrumental]", "duration": DURATION}


def _client(total):
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=total, connect=10), trust_env=False)


async def generate_music(mode: str, prompt: str, lyrics: str = "") -> MusicResult:
    key = os.getenv("FAL_KEY", "").strip()
    if not key:
        raise AIError("Музыка скоро появится.")
    body = music_request_body(mode, prompt, lyrics)
    return await with_retry(lambda: _once(key, body), attempts=2)


async def _once(key, body) -> MusicResult:
    fail = "Не удалось создать музыку. Попробуй позже."
    try:
        async with _client(300) as session:
            async with session.post(FAL_URL, proxy=proxy_url(), headers={"Authorization": f"Key {key}"},
                                    json=body, allow_redirects=False) as response:
                if response.status in (429, 500, 502, 503, 504):
                    raise TransientError("Сервис музыки перегружен. Попробуй позже.")
                if response.status != 200:
                    logging.getLogger(__name__).warning("fal upstream HTTP %s", response.status)
                    raise AIError(fail)
                payload = await response.json()
            audio = payload.get("audio") if isinstance(payload, dict) else None
            url = audio.get("url") if isinstance(audio, dict) else None
            if not isinstance(url, str) or urlsplit(url).scheme != "https":
                raise AIError(fail)
            async with session.get(url, proxy=proxy_url(), allow_redirects=False) as r:
                if r.status != 200:
                    raise AIError(fail)
                data = bytearray()
                async for chunk in r.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > MAX_AUDIO:
                        raise AIError("Аудио слишком большое.")
            if not data:
                raise AIError(fail)
            return MusicResult(bytes(data))
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError(fail) from None
    except (ValueError, TypeError, AttributeError):
        raise AIError(fail) from None
