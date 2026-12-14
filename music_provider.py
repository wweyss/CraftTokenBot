"""Music generation through fal.ai (fal-ai/ace-step) on the Queue API. Enabled only when FAL_KEY is set."""
from dataclasses import dataclass
from decimal import Decimal

import fal_client
from ai_provider import AIError

ENDPOINT = "fal-ai/ace-step"
DURATIONS = (30, 60)
DEFAULT_DURATION = 60  # seconds (Telegram bot flows)


@dataclass(frozen=True)
class MusicResult:
    data: bytes
    filename: str = "gpt-studio.mp3"
    api_usd: Decimal | None = None


def enabled() -> bool:
    return fal_client.enabled()


def music_request_body(mode: str, prompt: str, lyrics: str = "", duration: int = DEFAULT_DURATION):
    """mode 'song': style tags + lyrics (lyrics default to the prompt); 'beat': instrumental from style tags;
    'track': browser studio, vocal if lyrics are given, instrumental otherwise."""
    if mode not in ("song", "beat", "track"):
        raise AIError("Неизвестный тип музыки.")
    if duration not in DURATIONS:
        raise AIError("Длительность трека: 30 или 60 секунд.")
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 500:
        raise AIError("Опиши стиль музыки (1–500 символов).")
    lyrics = lyrics.strip() if isinstance(lyrics, str) else ""
    if mode == "song":
        lyrics = lyrics or prompt.strip()
    if len(lyrics) > 2000 or (mode == "song" and not lyrics):
        raise AIError("Текст песни должен содержать от 1 до 2000 символов.")
    if mode == "beat" or (mode == "track" and not lyrics):
        return {"tags": prompt.strip() + ", instrumental", "lyrics": "[instrumental]", "duration": duration}
    return {"tags": prompt.strip(), "lyrics": lyrics, "duration": duration}


async def generate_music(mode: str, prompt: str, lyrics: str = "", duration: int = DEFAULT_DURATION, **kw) -> MusicResult:
    body = music_request_body(mode, prompt, lyrics, duration)
    data, _ = await fal_client.run(ENDPOINT, body, "audio", "аудио", **kw)
    return MusicResult(data)
