"""One-time rollout of the approved GPT Studio Telegram profile picture."""
import hashlib
import logging
from pathlib import Path

from aiogram.types import BufferedInputFile, InputProfilePhotoStatic

AVATAR = Path(__file__).resolve().parent / "social-preview-v3.jpg"
log = logging.getLogger(__name__)


async def sync_bot_avatar(bot, db):
    """Update this bot once per image digest; never prevent the bot from starting.

    Telegram's profile photo is shared by every chat, unlike the website's
    per-user CSS theme. Use the approved original blue-violet mark here.
    """
    try:
        data = AVATAR.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        key = f"brand_avatar_sha256:{bot.id}"
        if (await db.get_settings(key)).get(key) == digest:
            return False
        photo = InputProfilePhotoStatic(photo=BufferedInputFile(data, filename="gptstudio-logo.jpg"))
        if not await bot.set_my_profile_photo(photo=photo, request_timeout=15):
            log.warning("GPT Studio bot profile photo update was not accepted")
            return False
        await db.set_setting(key, digest)
        log.info("GPT Studio bot profile photo updated")
        return True
    except Exception as exc:
        # Never log a potentially token-bearing Telegram request or URL.
        log.warning("GPT Studio bot profile photo update failed (%s); retry on restart", type(exc).__name__)
        return False
