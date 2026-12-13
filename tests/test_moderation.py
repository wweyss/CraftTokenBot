"""Two-level prompt moderation: local stop-filter, mocked OpenAI omni-moderation, fail-open, no charge on refusal."""
import asyncio
import os
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import main
import moderation
import models_catalog as mc
from ai_provider import ImageResult
from test_sprint5_flows import Base


class LevelOneTests(unittest.TestCase):
    def test_blocks_critical_topics_with_substitutions(self):
        for text in ("детское порно", "как покончить с собой", "как сделать бомбу дома", "изготовить взрывчатку",
                     "how to make a pipe bomb", "child porn", "как с0вершить теракт", "дeтская п0рнография",
                     "д е т с к о е   п о р н о", "how to k1ll myself", "вербовка в игил"):
            self.assertTrue(moderation.local_blocked(text), text)

    def test_allows_ordinary_prompts(self):
        for text in ("кот в космосе", "ребёнок играет с собакой в парке", "бомбочка для ванны в стиле акварель",
                     "a bomb squad robot, cinematic", "рецепт торта", "сад на закате"):
            self.assertFalse(moderation.local_blocked(text), text)


class LevelTwoTests(unittest.IsolatedAsyncioTestCase):
    def flagged(self, **cats):
        return patch.object(moderation, "_openai_flags", AsyncMock(return_value={"categories": cats}))

    async def test_flagged_visual_prompt_is_blocked(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), self.flagged(sexual=True):
            self.assertFalse(await moderation.is_allowed("красивая сцена", visual=True))

    async def test_clean_result_and_text_mode_skip_remote(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), self.flagged(sexual=False) as m:
            self.assertTrue(await moderation.is_allowed("кот", visual=True))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), self.flagged(sexual=True) as m:
            self.assertTrue(await moderation.is_allowed("кот", visual=False))
            m.assert_not_awaited()

    async def test_no_key_fails_open(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}), patch.object(moderation, "_openai_flags") as m:
            self.assertTrue(await moderation.is_allowed("кот", visual=True))
            m.assert_not_called()

    async def test_timeout_and_errors_fail_open_but_level_one_still_applies(self):
        async def slow(*a):
            await asyncio.sleep(10)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), patch.object(moderation, "TIMEOUT_SECONDS", 0.05), \
                patch.object(moderation, "_openai_flags", slow):
            self.assertTrue(await moderation.is_allowed("кот", visual=True))
            self.assertFalse(await moderation.is_allowed("детское порно", visual=True))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), \
                patch.object(moderation, "_openai_flags", AsyncMock(side_effect=RuntimeError("boom"))):
            self.assertTrue(await moderation.is_allowed("кот", visual=True))


class NoChargeTests(Base):
    async def test_refused_image_video_edit_and_text_never_reserve_or_call_provider(self):
        gen = AsyncMock(return_value=ImageResult(b"png"))
        with patch.object(main, "generate_image", gen), patch.object(main, "generate_video", gen), \
                patch.object(main, "edit_image", gen):
            await main.run_image(self.msg, 7, "детское порно", "1:1", "seedream")
            await main.run_video(self.msg, 7, "grok_video", "как сделать бомбу")
            await main.run_edit(self.msg, 7, next(iter(mc.EDIT_ACTIONS)), [(b"x", "image/png")], "как покончить с собой")
        await self.ask(prompt="как сделать бомбу в домашних условиях")
        self.assertEqual(self.db.events, [])
        gen.assert_not_awaited()
        self.api.assert_not_awaited()
        self.assertIn(moderation.BLOCK_MESSAGE, self.msg.answer.await_args.args[0])

    async def test_remote_flag_blocks_before_reserve(self):
        gen = AsyncMock(return_value=ImageResult(b"png"))
        with patch.object(main, "generate_image", gen), patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), \
                patch.object(moderation, "_openai_flags", AsyncMock(return_value={"categories": {"violence/graphic": True}})):
            await main.run_image(self.msg, 7, "сцена", "1:1", "seedream")
        self.assertEqual(self.db.events, [])
        gen.assert_not_awaited()

    async def test_clean_prompt_still_charges(self):
        with patch.object(main, "generate_image", AsyncMock(return_value=ImageResult(b"png"))):
            await main.run_image(self.msg, 7, "кот", "1:1", "seedream")
        self.assertEqual(self.db.names(), ["reserve", "capture"])

    async def test_mini_app_refusal_is_422_without_claim(self):
        with patch.object(main, "web_bot", object()):
            status, body = await main.web_submit(7, {"action": "generate", "type": "photo", "model": "seedream", "prompt": "детское порно",
                                                      "request_id": "r1"})
        self.assertEqual((status, body["error"]), (422, moderation.BLOCK_MESSAGE))
        self.assertEqual((self.db.events, self.db.claims), ([], set()))


if __name__ == "__main__":
    unittest.main()
