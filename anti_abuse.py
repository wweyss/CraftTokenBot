"""Server-side abuse protection for the browser platform: per-user hourly spend cap, global API-budget circuit breaker
(with a one-shot admin alert), per-IP rate limit and hard input limits (prompt length, photo signature / size / dimensions).

Everything here is enforced on the server; the client only mirrors the limits for convenience. The DB is the source of truth
for money (ledger), so the guard holds no balances of its own — only short-lived caches and the alert latch."""
import io
import logging
import time
from collections import deque

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ input limits
MAX_TEXT_PROMPT = 4000          # characters, chat / text models
MAX_MEDIA_PROMPT = 1500         # characters, Telegram Mini App image / video / photo editor
WEB_MEDIA_PROMPT = 4000         # characters, browser image / video / photo editor / prompt enhancer (one fixed-price generation)
# Browser text answers: the longer the allowed answer, the longer the input may be (cheap huge pastes are not a free ride).
TEXT_LENGTH_LIMITS = {"short": 2000, "medium": 6000, "long": 12000}   # characters of prompt + attached text
TEXT_LENGTH_FACTORS = {"short": 1, "medium": 5, "long": 20}           # price ceiling = start price x factor (capped by the model ceiling)
DEFAULT_TEXT_LENGTH = "medium"
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_SIDE = 2048           # longer side is downscaled before the provider call
MAX_PHOTO_PIXELS = 80_000_000   # refuse decompression bombs before decoding
TEXT_MAX_TOKENS = 10000         # explicit completion ceiling for browser text generations
MAX_TOKENS_CEILING = 10000      # nothing may ask OpenRouter for more than this

ERR_BUSY = "Дождитесь завершения текущих генераций."
ERR_USER_LIMIT = "Достигнут часовой лимит трат ({limit} монеток в час). Попробуйте позже."
ERR_OVERLOAD = "Высокая нагрузка на серверы нейросетей, попробуйте через пару минут."
ERR_IP = "Слишком много запросов. Попробуйте чуть позже."
ERR_PHOTO = "Не удалось обработать фото. Загрузите JPG, PNG или WEBP до 10 МБ."


class ImageRejected(ValueError):
    """The upload is not a usable JPEG / PNG / WEBP (safe to show to the user)."""


def sniff_image(data):
    """Real type from magic bytes — a client-declared type or file name is never trusted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def prompt_limit(action, length=None):
    """Hard character limit of a browser request; text answers depend on the chosen answer length."""
    if action == "text_request":
        return TEXT_LENGTH_LIMITS.get(length or DEFAULT_TEXT_LENGTH, TEXT_LENGTH_LIMITS[DEFAULT_TEXT_LENGTH])
    return WEB_MEDIA_PROMPT


def shrink_image(data, max_side=MAX_PHOTO_SIDE):
    """Validate (signature, size, dimensions) and downscale so the longer side is <= max_side.
    Returns (bytes, mime). Raises ImageRejected. Without Pillow a valid image is passed through unchanged."""
    mime = sniff_image(data) if isinstance(data, (bytes, bytearray)) else None
    if mime is None or not data or len(data) > MAX_PHOTO_BYTES:
        raise ImageRejected(ERR_PHOTO)
    try:
        from PIL import Image
    except ImportError:
        log.warning("Pillow is not installed: photos are not downscaled")
        return bytes(data), mime
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            if width < 1 or height < 1 or width * height > MAX_PHOTO_PIXELS:
                raise ImageRejected(ERR_PHOTO)
            if max(width, height) <= max_side:
                image.verify()
                return bytes(data), mime
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            image.thumbnail((max_side, max_side), Image.LANCZOS)
            out, fmt, options = io.BytesIO(), {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[mime], {}
            if fmt == "JPEG":
                image = image.convert("RGB") if image.mode not in ("RGB", "L") else image
                options = {"quality": 90, "optimize": True}
            elif fmt == "WEBP":
                options = {"quality": 90}
            else:
                options = {"optimize": True}
            image.save(out, fmt, **options)
    except ImageRejected:
        raise
    except Exception:  # corrupt / truncated / decompression bomb / unsupported mode
        raise ImageRejected(ERR_PHOTO) from None
    return out.getvalue(), mime


# ------------------------------------------------------------------ rate limit / budget guards
class AbuseGuard:
    """Per-user hourly spend cap + global API-USD circuit breaker + per-IP sliding window. `notify(text)` (async) alerts admins."""

    HEAVY_KINDS = ("image", "video")

    def __init__(self, db, *, user_cr_per_hour=300, global_usd_per_hour=10.0, notify=None, ip_limit=30, ip_window=600,
                 breaker_cache=30.0, clock=time.monotonic):
        self.db, self.notify, self.clock = db, notify, clock
        self.user_cr_per_hour, self.global_usd_per_hour = user_cr_per_hour, global_usd_per_hour
        self.ip_limit, self.ip_window, self.breaker_cache = ip_limit, ip_window, breaker_cache
        self._hits, self._checked, self._tripped = {}, None, False

    @classmethod
    def from_config(cls, db, config, notify=None):
        return cls(db, user_cr_per_hour=config.max_user_cr_per_hour, global_usd_per_hour=config.max_global_api_usd_per_hour, notify=notify)

    # -- per-user spend
    async def user_over_limit(self, uid, amount):
        """True when spending `amount` more would exceed the rolling one-hour budget of this user."""
        cap = await self.db.effective_cap(uid, self.user_cr_per_hour) if hasattr(self.db, "effective_cap") else self.user_cr_per_hour
        if cap <= 0:
            return False
        spent = int(await self.db.user_spend_last_hour(uid) or 0)
        return spent + int(amount) > cap

    def budget(self, amount, est_usd=None, heavy=False):
        """Limits handed to the database: the per-user hourly credit cap and (for expensive operations) the global API-USD
        ceiling are re-checked INSIDE the reserving transaction, where open reservations (with their estimated cost) are counted,
        so parallel requests from the site, Telegram and the Mini App cannot overshoot either budget."""
        return {"user_cr_per_hour": self.user_cr_per_hour, "est_usd": est_usd if heavy else None,
                "global_usd_per_hour": self.global_usd_per_hour if heavy else 0}

    # -- global circuit breaker
    async def heavy_paused(self):
        """True while api_usd spent over the last 60 minutes exceeds the ceiling. Admins are alerted once per trip."""
        if self.global_usd_per_hour <= 0:
            return False
        now = self.clock()
        if self._checked is not None and now - self._checked < self.breaker_cache:
            return self._tripped
        self._checked = now
        try:
            usd = float(await self.db.global_api_usd_last_hour() or 0)
        except Exception:
            log.error("global API budget check failed: expensive operations are blocked until it can be verified")
            self._checked = None
            return True  # fail closed: an unverifiable budget never lets an expensive operation start
        tripped = usd >= self.global_usd_per_hour
        first = tripped and not self._tripped
        self._tripped = tripped
        if first:
            log.error("circuit breaker tripped: %.2f USD in 60 min", usd)
            await self._alert(f"⚠️ GPT Studio: расход API за последние 60 минут ${usd:.2f} превысил лимит "
                              f"${self.global_usd_per_hour:.2f}. Генерации картинок, видео и фото поставлены на паузу.")
        return tripped

    async def _alert(self, text):
        if self.notify is None:
            return
        try:
            await self.notify(text)
        except Exception:
            log.warning("admin alert was not delivered")

    # -- per-IP sliding window (generation starts)
    def ip_allowed(self, ip):
        if not ip or self.ip_limit <= 0:
            return True
        now = self.clock()
        hits = self._hits.setdefault(ip, deque())
        while hits and now - hits[0] > self.ip_window:
            hits.popleft()
        if len(hits) >= self.ip_limit:
            return False
        hits.append(now)
        if len(self._hits) > 5000:  # bounded memory
            for key in [k for k, v in self._hits.items() if not v or now - v[-1] > self.ip_window]:
                del self._hits[key]
        return True

