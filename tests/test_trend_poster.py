import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from web_platform import WebPlatform


class PosterTests(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_cards_share_the_frame(self):
        platform = SimpleNamespace(_poster_lock=asyncio.Lock(), _poster_cache={})
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "video.mp4")
            with open(path, "wb") as stream:
                stream.write(b"fixture")
            jpg = bytes.fromhex("ffd8ffd9")
            with patch("subprocess.run", return_value=SimpleNamespace(stdout=jpg)) as run:
                responses = await asyncio.gather(*(WebPlatform._trend_poster(platform, path) for _ in range(3)))
                self.assertEqual(run.call_count, 1)
                for response in responses:
                    self.assertEqual(response.content_type, "image/jpeg")
                    self.assertEqual(response.body, jpg)
                os.unlink(path)
                self.assertEqual((await WebPlatform._trend_poster(platform, path)).status, 404)
