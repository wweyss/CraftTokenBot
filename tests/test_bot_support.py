"""Telegram support uses the same account-scoped CRM as the web app."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import main


class BotSupportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main._support_times.clear()
        main.support_sessions.entries.clear()
        self.db = AsyncMock()
        self.db.add_support_request.return_value = 41
        self.db.add_user_support_message.return_value = "ok"
        self.user = SimpleNamespace(id=12)
        self.msg = SimpleNamespace(from_user=self.user, text="Не пришли монетки", answer=AsyncMock(),
                                   bot=SimpleNamespace(id=88), reply_to_message=None)
        self.cb = SimpleNamespace(from_user=self.user, message=self.msg, answer=AsyncMock(), data="support:view:42")
        for name, value in (("db", self.db), ("register", AsyncMock()), ("navigate", AsyncMock()), ("notify_support_admins", AsyncMock())):
            p = patch.object(main, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(main._support_times.clear)
        self.addCleanup(main.support_sessions.entries.clear)

    async def test_direct_conversation_and_commands(self):
        main.support_sessions.set(12)
        self.assertEqual(await main.support_target(self.msg), {"support_id": 0, "support_force": False})
        self.msg.text = "/menu"
        self.assertFalse(await main.support_target(self.msg))
        self.msg.text = main.CHAT
        self.assertFalse(await main.support_target(self.msg))
        self.msg.text = "Простой вопрос"
        await main.support_submit(self.msg, 0)
        self.assertEqual(main.support_sessions.get(12), (41, False))
        main.navigate.assert_awaited_with(12, "help")
        self.assertEqual(await main.support_target(self.msg), {"support_id": 41, "support_force": False})

    async def test_operator_prompt_preserves_owner_and_force(self):
        self.cb.data = "support:operator"
        await main.support_action(self.cb)
        self.assertEqual(main.support_sessions.get(12), (0, True))
        self.assertEqual(await main.support_target(self.msg), {"support_id": 0, "support_force": True})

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

    async def test_screenshot_only_and_safe_notification(self):
        self.msg.text = None
        self.msg.photo = [SimpleNamespace(file_size=200)]
        storage = SimpleNamespace(delete=lambda key: None)
        with patch.object(main, "save_support_screenshot", AsyncMock(return_value=(storage, "safe-key"))) as save:
            await main.support_submit(self.msg, 0)
        save.assert_awaited_once_with(self.msg, self.msg.photo[-1])
        self.db.add_support_request.assert_awaited_once_with(12, "ticket", "📎 Скриншот", attachment_key="safe-key")
        notice = main.notify_support_admins.await_args.args[1]
        self.assertIn("№41", notice)
        self.assertIn("Есть скриншот", notice)
        self.assertNotIn("safe-key", notice)

    async def test_closed_thread_discards_new_image_and_no_notification(self):
        self.msg.document = SimpleNamespace(file_size=200)
        storage = SimpleNamespace(delete=Mock())
        self.db.add_user_support_message.return_value = "closed"
        with patch.object(main, "save_support_screenshot", AsyncMock(return_value=(storage, "safe-key"))):
            await main.support_submit(self.msg, 41)
        storage.delete.assert_called_once_with("safe-key")
        main.notify_support_admins.assert_not_awaited()

    async def test_bad_image_does_not_create_ticket_or_notify(self):
        self.msg.document = SimpleNamespace(file_size=200)
        with patch.object(main, "save_support_screenshot", AsyncMock(side_effect=ValueError("not image"))):
            await main.support_submit(self.msg, 0)
        self.db.add_support_request.assert_not_awaited()
        main.notify_support_admins.assert_not_awaited()


class BotSupportDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_image_is_written_to_private_storage(self):
        import io
        import tempfile
        from PIL import Image
        source = io.BytesIO()
        Image.new("RGB", (20, 10), "blue").save(source, "PNG")
        data = source.getvalue()

        async def download(file, *, destination, timeout):
            destination.write(data)
            destination.seek(0)
            return destination

        msg = SimpleNamespace(bot=SimpleNamespace(download=download))
        with tempfile.TemporaryDirectory() as root:
            with patch.object(main, "WebConfig", return_value=SimpleNamespace(storage_path=root, retention_days=30)):
                storage, key = await main.save_support_screenshot(msg, SimpleNamespace(file_size=len(data)))
                self.assertTrue(key.endswith(".jpg"))
                with Image.open(io.BytesIO(storage.read(key))) as saved:
                    self.assertEqual((saved.format, saved.size), ("JPEG", (20, 10)))
                with self.assertRaises(ValueError):
                    await main.save_support_screenshot(msg, SimpleNamespace(file_size=main.support_media.MAX_BYTES + 1))

    async def test_only_admins_notified_even_if_one_delivery_fails(self):
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("unavailable"), None]))
        with patch.object(main, "admin_ids", return_value=[101, 202]):
            await main.notify_support_admins(bot, "Обращение №1")
        self.assertEqual([c.args[0] for c in bot.send_message.await_args_list], [101, 202])
