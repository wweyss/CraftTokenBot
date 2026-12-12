"""OpenRouter text integration with explicitly opted-in, capped trial routes."""
import asyncio
import os
import random
import re
from dataclasses import dataclass, field, replace

import aiohttp

URL = "https://openrouter.ai/api/v1/chat/completions"
HTTP_REFERER = "https://gptstudio.local/"

MISTRAL_MODEL = "mistralai/mistral-nemo"
GPT_OSS_MODEL = "openai/gpt-oss-20b"
CLAUDE_MODEL = "anthropic/claude-sonnet-4.6"
MODEL_ALIASES = {
    "mistral-nemo": MISTRAL_MODEL,
    "gpt-oss-20b": GPT_OSS_MODEL,
    "claude": "anthropic/claude-sonnet-4.6",
    "claude-sonnet": "anthropic/claude-sonnet-4.6",
    "claude-sonnet-4.6": "anthropic/claude-sonnet-4.6",
    "gpt-4o": "openai/gpt-4o",
    "gemini-2.5-pro": "google/gemini-2.5-pro",
    "deepseek-chat": "deepseek/deepseek-chat",
}
MODEL_NAMES = {
    MISTRAL_MODEL: "Mistral Nemo",
    GPT_OSS_MODEL: "GPT-OSS-20B",
    "anthropic/claude-sonnet-4.6": "Claude Sonnet 4.6",
    "openai/gpt-4o": "GPT-4o",
    "google/gemini-2.5-pro": "Gemini 2.5 Pro",
    "deepseek/deepseek-chat": "DeepSeek V3",
}


def model_id(value: str) -> str:
    """Translate legacy short IDs to OpenRouter IDs; retain explicit variants."""
    base, sep, variant = value.strip().partition(":")
    if base.lower() in {"claude-3.7-sonnet", "anthropic/claude-3.7-sonnet"}:
        raise ValueError("Claude 3.7 Sonnet is unavailable on OpenRouter; choose anthropic/claude-sonnet-4.6 explicitly")
    normalized = MODEL_ALIASES.get(base.lower(), base) + (sep + variant if sep else "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+", normalized) or len(normalized) > 150:
        raise ValueError("OPENROUTER_MODEL must be an explicit OpenRouter model ID or supported legacy alias")
    return normalized


def env_value(name: str, legacy: str, default: str = "") -> str:
    """Only use the legacy name if the new variable is absent."""
    value = os.getenv(name)
    return (os.getenv(legacy, default) if value is None else value).strip()


class AIError(Exception):
    """A safe, user-facing error; never include credentials or raw API body."""


@dataclass(frozen=True)
class AIConfig:
    api_key: str = field(repr=False)
    model: str
    providers: tuple[str, ...]
    testers: frozenset[int]
    trial: bool = False
    gpt_provider: str = ""
    claude_test: bool = False
    paid_claude: bool = False

    def routes(self):
        routes = {"primary": self}
        if self.gpt_provider and self.trial:
            routes["gpt"] = replace(self, model=GPT_OSS_MODEL, providers=(self.gpt_provider,), gpt_provider="")
        if self.claude_test:
            routes["claude"] = replace(self, model=CLAUDE_MODEL, providers=("anthropic",),
                                       trial=True, gpt_provider="", claude_test=False, paid_claude=True)
        return routes

    @classmethod
    def from_env(cls):
        claude_flag = os.getenv("OPENROUTER_CLAUDE_TEST", "").strip() or "0"
        if claude_flag not in {"0", "1"}:
            raise ValueError("OPENROUTER_CLAUDE_TEST must be 0 or 1")
        if claude_flag == "1" and not os.getenv("OPENROUTER_API_KEY", "").strip():
            raise ValueError("Claude test requires OPENROUTER_API_KEY")
        key = env_value("OPENROUTER_API_KEY", "GETAPI_API_KEY")
        if not key:
            return None
        model = model_id(env_value("OPENROUTER_MODEL", "GETAPI_MODEL"))
        providers = tuple(x.strip() for x in env_value("OPENROUTER_PROVIDERS", "GETAPI_PROVIDERS").split(",") if x.strip())
        if not providers:
            raise ValueError("OPENROUTER_PROVIDERS must name approved OpenRouter model providers")
        try:
            testers = frozenset(int(x) for x in os.getenv("TEST_USER_IDS", "").split(",") if x.strip())
        except ValueError:
            raise ValueError("TEST_USER_IDS must be comma-separated Telegram IDs") from None
        if not 1 <= len(testers) <= 4 or any(x <= 0 or x >= 2**63 for x in testers):
            raise ValueError("TEST_USER_IDS must contain 1–4 valid Telegram IDs")
        # Nonzero upstream pricing is deliberately disabled by default.
        trial_value = env_value("OPENROUTER_TRIAL_ONLY", "GETAPI_TRIAL_ONLY", "0")
        if trial_value not in {"0", "1"}:
            raise ValueError("OPENROUTER_TRIAL_ONLY must be 0 or 1")
        gpt_provider = env_value("OPENROUTER_GPT_OSS_PROVIDER", "GETAPI_GPT_OSS_PROVIDER").lower()
        if gpt_provider and (gpt_provider != "darkbloom" or trial_value != "1"):
            raise ValueError("GPT-OSS trial requires darkbloom and OPENROUTER_TRIAL_ONLY=1")
        return cls(key, model, providers, testers, trial=trial_value == "1", gpt_provider=gpt_provider,
                   claude_test=claude_flag == "1")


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
    # OpenRouter max_price is in USD per million tokens. Keep existing caps.
    ceiling = 0.05 if config.trial else 0
    model = model_id(config.model)
    is_gpt = model.split(":", 1)[0] == GPT_OSS_MODEL
    paid_claude = config.paid_claude and model == CLAUDE_MODEL and config.trial and config.providers == ("anthropic",)
    body = {
        "model": model,
        "messages": [{"role": "system", "content": instruction}, *context, {"role": "user", "content": prompt}],
        "max_tokens": 1000 if paid_claude else 600 if is_gpt else 400,
        "stream": False,
        "provider": {
            "only": list(config.providers),
            "allow_fallbacks": False,
            "max_price": {"prompt": 3, "completion": 15} if paid_claude else
                         {"prompt": ceiling, "completion": 0.10 if is_gpt and config.trial else ceiling},
        },
    }
    if is_gpt:
        body["reasoning"] = {"effort": "low"}
    return body


class TransientError(AIError):
    """Temporary upstream failure (429/5xx/network); safe to retry."""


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


async def generate(config: AIConfig, mode: str, context: list[dict], prompt: str) -> str:
    return await with_retry(lambda: _generate_once(config, mode, context, prompt))


async def _generate_once(config: AIConfig, mode: str, context: list[dict], prompt: str) -> str:
    timeout = aiohttp.ClientTimeout(total=60, connect=10)
    try:
        # trust_env=False: never route the Authorization header via HTTP(S)_PROXY from env.
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(
                URL,
                headers={"Authorization": f"Bearer {config.api_key}", "HTTP-Referer": HTTP_REFERER},
                json=request_body(config, mode, context, prompt),
                allow_redirects=False,
            ) as response:
                if response.status in RETRY_STATUSES:
                    raise TransientError("GPTStudio временно перегружен. Попробуй позже.")
                if response.status in (401, 402, 403):
                    raise AIError("AI GPTStudio временно недоступен. Попробуй позже.")
                if response.status != 200:
                    raise AIError("Выбранная модель или ценовой маршрут недоступны. Попробуй позже.")
                data = await response.json()
                choice = data["choices"][0]
                if data.get("error") or choice.get("error") or choice.get("finish_reason") == "error":
                    raise AIError("GPTStudio не смог выполнить запрос. Попробуй позже.")
                result = choice["message"]["content"]
                if not isinstance(result, str) or not result.strip():
                    raise AIError("Модель вернула пустой ответ.")
                return result.strip()
    except (aiohttp.ClientError, TimeoutError):
        raise TransientError("Не удалось получить ответ от AI. Попробуй позже.") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise AIError("Не удалось получить ответ от AI. Попробуй позже.") from None
