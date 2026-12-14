"""fal.ai Queue API client: submit -> poll status -> fetch result -> download the file.

Used for ACE-Step music and Kling video. Enabled only when FAL_KEY is set; without it every call raises FalUnavailable
(a safe Russian message) and the app keeps working. Requests go through the same explicit Xray proxy (HTTPS_PROXY) as all
other external AI traffic, with timeouts and retries; the key is only ever sent to queue.fal.run and never logged.
Any failure raises AIError, so the caller (Reserve -> API -> Capture/Refund) always returns the reservation.
"""
import asyncio
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlsplit

import aiohttp

from spool import Spooled
from ai_provider import AIError, TransientError, UnknownOutcome, proxy_url, with_retry

QUEUE_URL = "https://queue.fal.run"
QUEUE_HOST = "queue.fal.run"
MAX_FILE = 49 * 1024 * 1024
DEADLINE = 290.0        # seconds for the whole queue job (music / video)
POLL_INTERVAL = 3.0
MAX_POLL_ERRORS = 5     # consecutive transient status failures tolerated
RETRY_STATUSES = {429, 500, 502, 503, 504}
UNAVAILABLE = "Модели fal.ai временно недоступны. Попробуйте позже."
ENDPOINT = re.compile(r"[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*){1,5}")
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{6,80}")
log = logging.getLogger(__name__)


class FalUnavailable(AIError):
    """FAL_KEY is not configured: fal.ai models are temporarily unavailable."""


def api_key() -> str:
    return os.getenv("FAL_KEY", "").strip()


def enabled() -> bool:
    return bool(api_key())


def _session(total):
    # trust_env=False: no implicit env proxies; the Xray proxy is passed explicitly per request.
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=total, connect=10, sock_read=60), trust_env=False)


def _auth():
    return {"Authorization": f"Key {api_key()}"}


def _queue_url(value) -> str | None:
    """Only https URLs on queue.fal.run are trusted (the key is sent there)."""
    if isinstance(value, str):
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname == QUEUE_HOST and not parts.username:
            return value
    return None


def _fallback_urls(endpoint, request_id):
    # fal addresses status/result by "owner/app" even for sub-paths (e.g. fal-ai/kling-video/v2.1/...)
    app = "/".join(endpoint.split("/")[:2])
    base = f"{QUEUE_URL}/{app}/requests/{request_id}"
    return base + "/status", base


async def _submit(session, endpoint, body):
    """POST the paid job. Only an explicit refusal (429/503) or a failure to connect is retried; once the request may have
    reached fal (timeout, dropped connection, 500/502/504) the outcome is UNKNOWN and the POST is never repeated."""
    try:
        async with session.post(f"{QUEUE_URL}/{endpoint}", proxy=proxy_url(), headers=_auth(), json=body,
                                allow_redirects=False) as response:
            if response.status in (429, 503):
                raise TransientError("Сервис генерации перегружен. Попробуйте позже.")
            if response.status in RETRY_STATUSES:
                raise UnknownOutcome("Сервис генерации не подтвердил запуск.")
            if response.status not in (200, 201, 202):
                log.warning("fal submit HTTP %s", response.status)
                raise AIError("Не удалось запустить генерацию. Попробуйте позже.")
            job = await response.json()
    except aiohttp.ClientConnectorError:
        raise TransientError("Не удалось запустить генерацию. Попробуйте позже.") from None  # never connected: nothing was sent
    except (aiohttp.ClientError, TimeoutError):
        raise UnknownOutcome("Сервис генерации не подтвердил запуск.") from None
    request_id = job.get("request_id") if isinstance(job, dict) else None
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        raise AIError("Не удалось запустить генерацию. Попробуйте позже.")
    status_url, result_url = _fallback_urls(endpoint, request_id)
    return request_id, _queue_url(job.get("status_url")) or status_url, _queue_url(job.get("response_url")) or result_url


async def _wait(session, status_url, deadline, interval):
    errors, waited = 0, 0.0
    while True:
        try:
            async with session.get(status_url, proxy=proxy_url(), headers=_auth(), allow_redirects=False) as response:
                if response.status in RETRY_STATUSES:
                    raise TransientError("status")
                if response.status == 202:  # Accepted: still IN_QUEUE / IN_PROGRESS, keep polling
                    status = {"status": "IN_PROGRESS"}
                elif response.status != 200:
                    log.warning("fal status HTTP %s", response.status)
                    raise AIError("Не удалось получить статус генерации.")
                else:
                    status = await response.json()
            errors = 0
        except (TransientError, aiohttp.ClientError, TimeoutError):
            errors += 1
            if errors >= MAX_POLL_ERRORS:
                raise AIError("Сервис генерации не отвечает. Попробуйте позже.") from None
            status = {}
        state = str(status.get("status", "")).upper() if isinstance(status, dict) else ""
        if state == "COMPLETED":
            if isinstance(status, dict) and status.get("error"):
                raise AIError("Не удалось выполнить генерацию. Попробуйте позже.")
            return
        if state in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
            raise AIError("Не удалось выполнить генерацию. Попробуйте позже.")
        if waited >= deadline:
            raise AIError("Генерация не успела завершиться. Попробуйте позже.")
        await asyncio.sleep(interval)
        waited += interval


async def _result(session, result_url):
    async with session.get(result_url, proxy=proxy_url(), headers=_auth(), allow_redirects=False) as response:
        if response.status in RETRY_STATUSES:
            raise TransientError("Сервис генерации перегружен. Попробуйте позже.")
        if response.status != 200:
            log.warning("fal result HTTP %s", response.status)
            raise AIError("Не удалось получить результат генерации.")
        payload = await response.json()
    if not isinstance(payload, dict):
        raise AIError("Не удалось получить результат генерации.")
    return payload


SPOOL_MIN_FREE = 256 * 1024 * 1024  # never fill the disk: keep at least this much free after the largest allowed download


def spool_dir():
    path = os.getenv("FAL_SPOOL_DIR", "").strip() or tempfile.gettempdir()
    os.makedirs(path, exist_ok=True)
    return path


def sweep_spool(max_age=3600):
    """Remove spool files left behind by a crash (older than max_age seconds). Returns the count."""
    import time
    removed, folder = 0, spool_dir()
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.startswith("fal-") and name.endswith(".part"):
            try:
                if time.time() - os.path.getmtime(path) > max_age:
                    os.remove(path)
                    removed += 1
            except OSError:
                pass
    return removed


async def _download(session, url, label, *, to_disk=False):
    """Bytes of the provider file; with to_disk=True a Spooled temp file: chunks go straight to disk (no whole file in RAM),
    the free disk space is checked first and the temp file is removed on every failure."""
    if not isinstance(url, str) or urlsplit(url).scheme != "https":
        raise AIError(f"Сервис не вернул {label}. Попробуйте позже.")
    if to_disk:
        folder = spool_dir()
        if shutil.disk_usage(folder).free < MAX_FILE + SPOOL_MIN_FREE:
            log.warning("fal download refused: not enough free disk space")
            raise AIError("Сервис временно перегружен. Попробуйте позже.")
    async with session.get(url, proxy=proxy_url(), allow_redirects=False) as response:
        if response.status != 200:
            raise AIError(f"Сервис не вернул {label}. Попробуйте позже.")
        if not to_disk:
            data = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                data.extend(chunk)
                if len(data) > MAX_FILE:
                    raise AIError("Файл слишком большой.")
            if not data:
                raise AIError("Сервис вернул пустой файл.")
            return bytes(data)
        handle, path = tempfile.mkstemp(prefix="fal-", suffix=".part", dir=folder)
        size, ok = 0, False
        try:
            with os.fdopen(handle, "wb") as out:
                async for chunk in response.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise AIError("Файл слишком большой.")
                    out.write(chunk)
            if not size:
                raise AIError("Сервис вернул пустой файл.")
            ok = True
            return Spooled(path, size)
        finally:
            if not ok:  # cancelled / failed / oversized: nothing stays on disk
                try:
                    os.remove(path)
                except OSError:
                    pass


def file_url(payload, key):
    """URL of payload[key] ({'url': ...}); also accepts the first element of a list. None when absent."""
    item = payload.get(key) if isinstance(payload, dict) else None
    if isinstance(item, list) and item:
        item = item[0]
    url = item.get("url") if isinstance(item, dict) else None
    return url if isinstance(url, str) and urlsplit(url).scheme == "https" else None


async def run(endpoint: str, body: dict, output_key: str, label: str, *, deadline: float | None = None,
              interval: float | None = None, on_request=None, resume: str | None = None, to_disk: bool = False) -> tuple[bytes, dict]:
    """Queue a job, wait for it and download payload[output_key].url -> (file bytes, result payload).
    on_request(request_id) is awaited right after fal accepted the job (persist it); resume=<request_id> skips the paid POST
    and keeps polling that job (restart recovery). An unknown POST outcome raises UnknownOutcome and is never re-sent."""
    if not enabled():
        raise FalUnavailable(UNAVAILABLE)
    if not ENDPOINT.fullmatch(endpoint):
        raise AIError("Неизвестная модель.")
    deadline = DEADLINE if deadline is None else deadline
    interval = POLL_INTERVAL if interval is None else interval
    try:
        async with _session(deadline + 120) as session:
            if resume is not None:
                if not REQUEST_ID.fullmatch(str(resume)):
                    raise AIError("Не удалось выполнить генерацию. Попробуйте позже.")
                request_id = str(resume)
                status_url, result_url = _fallback_urls(endpoint, request_id)
            else:
                request_id, status_url, result_url = await with_retry(lambda: _submit(session, endpoint, body), attempts=3)
                if on_request is not None:
                    await on_request(request_id)
            await _wait(session, status_url, deadline, interval)
            payload = await with_retry(lambda: _result(session, result_url), attempts=3)
            url = file_url(payload, output_key)
            if not url:
                raise AIError(f"Сервис не вернул {label}. Попробуйте позже.")
            return await with_retry(lambda: _download(session, url, label, to_disk=to_disk), attempts=2), payload
    except (aiohttp.ClientError, TimeoutError):
        raise UnknownOutcome("Не удалось выполнить генерацию. Попробуйте позже.") from None  # after the POST: the job may still finish
    except (ValueError, TypeError, AttributeError):
        raise AIError("Не удалось выполнить генерацию. Попробуйте позже.") from None


# ------------------------------------------------------------------ Kling video
KLING_BASE = "fal-ai/kling-video/v2.1/standard"


@dataclass(frozen=True)
class FalVideo:
    data: "bytes | Spooled"
    api_usd: Decimal | None = None
    filename: str = "gpt-studio.mp4"


def kling_request(prompt: str, duration: int, first_frame=None):
    """-> (endpoint, body). With a start frame: image-to-video (image_url as a data URI); otherwise text-to-video."""
    import base64
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1000:
        raise AIError("Описание должно содержать от 1 до 1000 символов.")
    if duration not in (5, 10):
        raise AIError("Длительность видео: 5 или 10 секунд.")
    body = {"prompt": prompt.strip(), "duration": str(duration)}
    if first_frame:
        data, mime = first_frame
        body["image_url"] = f"data:{mime};base64,{base64.b64encode(data).decode()}"
        return f"{KLING_BASE}/image-to-video", body
    body["aspect_ratio"] = "16:9"
    return f"{KLING_BASE}/text-to-video", body


async def generate_kling(prompt: str, duration: int = 5, first_frame=None, **kw) -> FalVideo:
    endpoint, body = kling_request(prompt, duration, first_frame)
    data, _ = await run(endpoint, body, "video", "видео", **kw)
    return FalVideo(data)


# ------------------------------------------------------------------ FLUX.1 [dev]
FLUX_DEV = "fal-ai/flux/dev"
FLUX_DEV_I2I = "fal-ai/flux/dev/image-to-image"
# aspect ratio -> fal image_size (an enum name or an explicit size); "auto" with a reference sends no size (fal keeps its shape)
FLUX_SIZES = {"1:1": "square_hd", "4:3": "landscape_4_3", "3:4": "portrait_4_3", "16:9": "landscape_16_9", "9:16": "portrait_16_9",
              "4:5": {"width": 896, "height": 1120}}


@dataclass(frozen=True)
class FalImage:
    data: bytes
    api_usd: Decimal | None = None
    filename: str = "gpt-studio.png"


def flux_request(prompt: str, ratio: str = "1:1", refs=None):
    """-> (endpoint, body). With a reference photo: image-to-image (the first photo, as a data URI); otherwise text-to-image."""
    import base64
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1000:
        raise AIError("Описание должно содержать от 1 до 1000 символов.")
    body = {"prompt": prompt.strip(), "num_images": 1, "output_format": "png", "enable_safety_checker": True}
    if refs:
        data, mime = refs[0]
        if mime not in ("image/jpeg", "image/png", "image/webp") or not data:
            raise AIError("Поддерживаются фото JPG, PNG и WEBP.")
        body["image_url"] = f"data:{mime};base64,{base64.b64encode(data).decode()}"
        body["strength"] = 0.85
        if ratio in FLUX_SIZES:
            body["image_size"] = FLUX_SIZES[ratio]
        return FLUX_DEV_I2I, body
    body["image_size"] = FLUX_SIZES.get(ratio, "square_hd")
    return FLUX_DEV, body


async def generate_flux(prompt: str, ratio: str = "1:1", refs=None, **kw) -> FalImage:
    endpoint, body = flux_request(prompt, ratio, refs)
    data, _ = await run(endpoint, body, "images", "изображение", **kw)
    return FalImage(data)
