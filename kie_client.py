"""Kie.ai gateway (https://api.kie.ai): optional second provider for media and chat, and the Suno music backend.

* Enabled only when KIE_API_KEY (or the legacy SUNO_API_KEY) is set; the key goes only to KIE_BASE_URL and is never logged.
* Media jobs use the generic task API (POST /api/v1/jobs/createTask -> GET /api/v1/jobs/recordInfo). Which catalog model is
  served through which Kie model id is configured explicitly in KIE_MEDIA_MODELS (JSON {"<catalog key>": "<kie model id>"});
  nothing is routed to Kie that is not listed there (ids / payloads are not guessed).
* Kie result links expire after 14 days: every file is downloaded to OUR storage right after the task finishes and only
  bytes / spooled files are returned — a Kie URL is never stored or shown to the user.
* Downloads accept only public https hosts under the Kie / Suno CDN suffixes (SSRF guard), without redirects, with a size cap.
* Polling has a hard deadline; an expired deadline raises a plain AIError, so the caller refunds the reservation (Reserve ->
  API -> Capture / Refund). A POST whose outcome is unknown raises UnknownOutcome and is never re-sent.
"""
import asyncio
import json
import logging
import os
import re
from urllib.parse import quote

import aiohttp

import fal_client
from ai_provider import AIError, TransientError, UnknownOutcome, proxy_url, public_https_url, with_retry

DEFAULT_BASE = "https://api.kie.ai"
MEDIA_HOSTS = ("kie.ai", "aiquickdraw.com", "redpandaai.co", "suno.ai", "suno.com")
TASK_ID = re.compile(r"[A-Za-z0-9_-]{6,80}")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{1,80}")
RETRY_STATUSES = {429, 500, 502, 503, 504}
POLL_INTERVAL = 4.0
MEDIA_DEADLINE = 900.0       # hard cap for a media task (seconds); afterwards the reservation is refunded
CHAT_DEADLINE = 120
log = logging.getLogger(__name__)


def api_key() -> str:
    return (os.getenv("KIE_API_KEY") or os.getenv("SUNO_API_KEY") or "").strip()


def enabled() -> bool:
    return bool(api_key())


def base_url() -> str:
    value = (os.getenv("KIE_BASE_URL") or os.getenv("SUNO_API_BASE_URL") or DEFAULT_BASE).strip().rstrip("/")
    return value if value.startswith("https://") else DEFAULT_BASE


def auth() -> dict:
    return {"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"}


def session(total):
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=total, connect=10, sock_read=60), trust_env=False)


def media_hosts() -> tuple:
    extra = tuple(x.strip().lower().lstrip(".") for x in os.getenv("KIE_MEDIA_HOSTS", "").split(",") if x.strip())
    return MEDIA_HOSTS + extra


def safe_media_url(url) -> bool:
    return public_https_url(url, media_hosts())


def _load_map(name) -> dict:
    try:
        data = json.loads(os.getenv(name) or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and MODEL_ID.fullmatch(v)}


def media_route(catalog_key: str):
    """Kie model id for a catalog key (KIE_MEDIA_MODELS), or None when Kie is off / the model is not routed through it."""
    return _load_map("KIE_MEDIA_MODELS").get(catalog_key) if enabled() else None


def chat_route(model: str):
    """Kie chat model for an OpenRouter model id (KIE_CHAT_ROUTES), or None."""
    return _load_map("KIE_CHAT_ROUTES").get(model) if enabled() else None


async def download(sess, url, label, *, to_disk=False):
    """Copy a Kie file onto this server at once (links live 14 days). Refuses hosts outside the Kie / Suno CDNs."""
    if not safe_media_url(url):
        log.warning("kie download refused: host is not allowed")
        raise AIError(f"Сервис не вернул {label}. Попробуйте позже.")
    return await fal_client._download(sess, url, label, to_disk=to_disk)


async def _json_request(sess, method, path, **kw):
    try:
        async with sess.request(method, base_url() + path, proxy=proxy_url(), headers=auth(), allow_redirects=False, **kw) as response:
            if response.status in (429, 455):
                raise TransientError("Сервис перегружен. Попробуйте позже.")
            if response.status in RETRY_STATUSES:
                raise (UnknownOutcome if method == "POST" else TransientError)("Сервис не подтвердил запрос.")
            if response.status != 200:
                raise AIError("Сервис недоступен. Попробуйте позже.")
            payload = await response.json()
    except aiohttp.ClientConnectorError:
        raise TransientError("Не удалось связаться с сервисом. Попробуйте позже.") from None
    except (aiohttp.ClientError, TimeoutError):
        raise (UnknownOutcome if method == "POST" else TransientError)("Сервис не ответил.") from None
    if not isinstance(payload, dict):
        raise AIError("Сервис вернул некорректный ответ.")
    code = payload.get("code")
    if code in (429, 455):
        raise TransientError("Сервис перегружен. Попробуйте позже.")
    if code is not None and code != 200:
        raise AIError("Сервис отклонил запрос.")
    return payload.get("data")


async def create_task(sess, model_id, payload) -> str:
    data = await _json_request(sess, "POST", "/api/v1/jobs/createTask", json={"model": model_id, "input": payload})
    task = data.get("taskId") if isinstance(data, dict) else None
    if not isinstance(task, str) or not TASK_ID.fullmatch(task):
        raise AIError("Не удалось запустить генерацию. Попробуйте позже.")
    return task


def result_urls(data) -> list:
    raw = (data or {}).get("resultJson")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    urls = (parsed or {}).get("resultUrls") if isinstance(parsed, dict) else None
    return [u for u in urls if isinstance(u, str)] if isinstance(urls, list) else []


class ResultUrls(list):
    """Result URLs of a finished task; `.api_usd` = the actual USD of the task (credits consumed x $0.005) when Kie reported it."""
    api_usd = None


async def wait_task(sess, task_id, deadline=MEDIA_DEADLINE, interval=POLL_INTERVAL, model_id=None) -> list:
    """Poll until success -> result URLs. A failed task or an expired deadline raise AIError (the caller refunds).
    The credits Kie reports as consumed are converted by provider_prices.kie_task_usd and become the model's observed live rate."""
    waited, errors = 0.0, 0
    while True:
        try:
            data = await _json_request(sess, "GET", "/api/v1/jobs/recordInfo?taskId=" + quote(task_id, safe=""))
            errors = 0
        except TransientError:
            errors += 1
            if errors >= 10:
                raise AIError("Сервис не отвечает. Попробуйте позже.") from None
            data = None
        state = str((data or {}).get("state") or "").lower() if isinstance(data, dict) else ""
        if state == "success":
            urls = result_urls(data)
            if not urls:
                raise AIError("Сервис не вернул файл. Попробуйте позже.")
            found = ResultUrls(urls)
            try:
                import provider_prices
                found.api_usd = provider_prices.kie_task_usd(data)
                if found.api_usd and model_id:
                    provider_prices.record_kie_usd(model_id, found.api_usd)
            except Exception:
                log.warning("kie task cost was not recorded")
            return found
        if state == "fail":
            raise AIError("Не удалось выполнить генерацию. Попробуйте позже.")
        if waited >= deadline:
            raise AIError("Генерация заняла слишком много времени. Монетки возвращены.")
        await asyncio.sleep(interval)
        waited += interval


async def run_media(catalog_key, payload, label, *, deadline=MEDIA_DEADLINE, interval=POLL_INTERVAL, to_disk=False, usd_out=None):
    """Generic Kie media task -> downloaded file (bytes or Spooled). Raises AIError when the model is not routed / on any failure.
    `usd_out` (a list) receives the actual USD of the task so the caller can store it in ledger.api_usd."""
    model_id = media_route(catalog_key)
    if not model_id:
        raise AIError("Сервис временно недоступен.")
    try:
        async with session(deadline + 120) as sess:
            task = await create_task(sess, model_id, payload)
            urls = await wait_task(sess, task, deadline, interval, model_id=model_id)
            if usd_out is not None and getattr(urls, "api_usd", None):
                usd_out.append(urls.api_usd)
            return await with_retry(lambda: download(sess, urls[0], label, to_disk=to_disk), attempts=2)
    except (aiohttp.ClientError, TimeoutError):
        raise UnknownOutcome("Не удалось выполнить генерацию. Попробуйте позже.") from None
