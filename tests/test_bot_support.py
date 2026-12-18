"""Telegram support uses the same account-scoped CRM as the web app."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import main


class BotSupportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main._support_times.clear()
        self.db = AsyncMock()
        self.db.add_support_request.return_value = 41
        self.db.add_user_support_message.return_value = "ok"
        self.user = SimpleNamespace(id=12)
        self.msg = SimpleNamespace(from_user=self.user, text="Не пришли монетки", answer=AsyncMock(),
                                   bot=SimpleNamespace(id=88), reply_to_message=None)
        self.cb = SimpleNamespace(from_user=self.user, message=self.msg, answer=AsyncMock(), data="support:view:42")
        for name, value in (("db", self.db), ("register", AsyncMock()), ("navigate", AsyncMock())):
            p = patch.object(main, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(main._support_times.clear)

    async def test_only_direct_bot_replies(self):
        self.assertFalse(await main.support_target(self.msg))
        parent = self.msg.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=1), text=main.SUPPORT_NEW)
        self.assertFalse(await main.support_target(self.msg))
        parent.from_user.id = 88
        self.assertEqual(await main.support_target(self.msg), {"support_id": 0})
        parent.text = "💬 Ответ поддержки GPT Studio №41\n\nОтвет"
        self.assertEqual(await main.support_target(self.msg), {"support_id": 41})
        self.msg.text = "/menu"
        self.assertFalse(await main.support_target(self.msg))

    async def test_new_and_rate_limit(self):
        for _ in range(4):
            await main.support_submit(self.msg, 0)
        self.assertEqual(self.db.add_support_request.await_count, 3)
        self.db.add_support_request.assert_awaited_with(12, "ticket", self.msg.text)
        self.assertIn("лимит", self.msg.answer.await_args.args[0])

    async def test_private_threads(self):
        self.db.user_support_threads.return_value = [
            dict(id=41, status="done", messages=[dict(author="support", text="Личный ответ")])]
        await main.support_action(self.cb)
        self.db.user_support_threads.assert_awaited_once_with(12)
        self.assertNotIn("Личный ответ", self.msg.answer.await_args.args[0])
        self.cb.data = "support:view:41"
        await main.support_action(self.cb)
        text, opts = self.msg.answer.await_args
        self.assertIn("Личный ответ", text[0])
        self.assertNotIn("support:reply:", str(opts["reply_markup"]))

    async def test_thread_owner_and_closed(self):
        self.db.add_user_support_message.return_value = "closed"
        await main.support_submit(self.msg, 41)
        self.db.add_user_support_message.assert_awaited_once_with(41, 12, self.msg.text)
        self.assertIn("закрыто", self.msg.answer.await_args.args[0])
        self.db.add_support_request.assert_not_awaited()

    async def test_invalid_or_failed(self):
        for self.msg.text in ("a" * 501, "123456", " "):
            await main.support_submit(self.msg, 0)
        self.db.add_support_request.assert_not_awaited()
        self.msg.text = "Не пришёл платёж"
        self.db.add_support_request.side_effect = RuntimeError()
        await main.support_submit(self.msg, 0)
        self.assertIn("Не удалось", self.msg.answer.await_args.args[0])
