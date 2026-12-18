import hashlib
import unittest
from unittest.mock import AsyncMock, Mock

from PIL import Image

import brand_assets


class BrandAvatarTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = Mock(id=123)
        self.bot.set_my_profile_photo = AsyncMock(return_value=True)
        self.db = Mock()
        self.db.get_settings = AsyncMock(return_value={})
        self.db.set_setting = AsyncMock()
        self.key = "brand_avatar_sha256:123"
        self.digest = hashlib.sha256(brand_assets.AVATAR.read_bytes()).hexdigest()

    async def test_updates_once_and_records_only_after_acceptance(self):
        self.assertTrue(await brand_assets.sync_bot_avatar(self.bot, self.db))
        self.bot.set_my_profile_photo.assert_awaited_once()
        photo = self.bot.set_my_profile_photo.call_args.kwargs["photo"]
        self.assertEqual(photo.photo.data, brand_assets.AVATAR.read_bytes())
        self.db.set_setting.assert_awaited_once_with(self.key, self.digest)
        self.db.get_settings.return_value = {self.key: self.digest}
        self.assertFalse(await brand_assets.sync_bot_avatar(self.bot, self.db))
        self.bot.set_my_profile_photo.assert_awaited_once()

    async def test_rejection_does_not_record_success(self):
        self.bot.set_my_profile_photo.return_value = False
        self.assertFalse(await brand_assets.sync_bot_avatar(self.bot, self.db))
        self.db.set_setting.assert_not_awaited()

    async def test_network_failure_does_not_stop_bot(self):
        self.bot.set_my_profile_photo.side_effect = TimeoutError()
        self.assertFalse(await brand_assets.sync_bot_avatar(self.bot, self.db))
        self.db.set_setting.assert_not_awaited()

    async def test_avatar_is_square_and_supported(self):
        with Image.open(brand_assets.AVATAR) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(*image.size)
            self.assertGreaterEqual(image.width, 512)
