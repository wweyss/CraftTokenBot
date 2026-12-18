"""Support routing, group authorization, durable mapping and duplicate reply protection."""
import os
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot_support import GroupConfig, SupportRouting, SupportSessions, redact
from database import Database


def context(**changes):
    data = {"id": 41, "user_id": 10, "user_message_id": 8, "kind": "ticket", "status": "new", "username": "demo",
            "telegram_id": 10, "text": "Как пользоваться библиотекой?", "ai_needs_human": False,
            "balance": {"paid_credits": 400, "bonus_credits": 30}, "has_attachment": False}
    data.update(changes)
    return data


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = AsyncMock()
        self.ctx = context()
        self.db.support_routing_context.side_effect = lambda *a, **k: dict(self.ctx)
        self.db.request_support_operator.return_value = True
        self.db.claim_support_card.return_value = True
        self.db.support_card_ticket.return_value = 41
        self.bot = SimpleNamespace(id=100, send_message=AsyncMock(return_value=SimpleNamespace(message_id=7)),
                                   get_chat=AsyncMock(return_value=SimpleNamespace(type="supergroup", username=None)))
        self.platform = AsyncMock()
        self.notice = AsyncMock()
        self.route = SupportRouting(self.db, self.bot, self.platform, lambda: {22}, self.notice, GroupConfig(-100123, 5))

    async def test_simple_auto_answer_uses_same_responder_and_no_group_message(self):
        async def triage(rid):
            self.ctx["status"] = "auto"
        self.platform.triage_ticket.side_effect = triage
        self.assertEqual(await self.route.route(41), "auto")
        self.platform.triage_ticket.assert_awaited_once_with(41)
        self.bot.send_message.assert_not_awaited()
        self.notice.assert_not_awaited()

    async def test_payment_never_calls_model_and_is_sent_to_private_group(self):
        self.ctx = context(text="Не пришли монетки после оплаты. 1111 2222 3333 4444",
                           payment={"status": "pending", "credits": 1000, "created_at": datetime.now(timezone.utc)})
        self.assertEqual(await self.route.route(41), "group")
        self.platform.triage_ticket.assert_not_awaited()
        sent = self.bot.send_message.await_args
        self.assertEqual(sent.args[0], -100123)
        self.assertIn("400 🪙", sent.args[1])
        self.assertIn("pending", sent.args[1])
        self.assertNotIn("1111 2222", sent.args[1])
        self.assertEqual(sent.kwargs["message_thread_id"], 5)
        self.db.finish_support_card.assert_awaited_once_with(41, 8, -100123, 7)

    async def test_forced_human_and_attachment_bypass_ai(self):
        for force, attachment in ((True, False), (False, True)):
            self.ctx = context(has_attachment=attachment)
            self.assertEqual(await self.route.route(41, force=force), "group")
        self.platform.triage_ticket.assert_not_awaited()

    async def test_classifier_no_answer_or_error_falls_back_to_operator(self):
        self.platform.triage_ticket.side_effect = RuntimeError("AI unavailable")
        self.assertEqual(await self.route.route(41), "group")
        self.db.request_support_operator.assert_awaited_once()

    async def test_already_answered_ticket_does_not_reopen_on_late_routing(self):
        self.ctx = context(status="answered", ai_needs_human=True)
        self.assertEqual(await self.route.route(41, force=True), "answered")
        self.db.request_support_operator.assert_not_awaited()
        self.bot.send_message.assert_not_awaited()

    async def test_missing_group_uses_minimal_fallback(self):
        self.route.config = GroupConfig()
        self.ctx = context(text="Не пришла оплата PRIVATE")
        self.assertEqual(await self.route.route(41), "fallback")
        self.bot.send_message.assert_not_awaited()
        self.assertNotIn("PRIVATE", self.notice.await_args.args[1])

    async def test_public_group_never_receives_private_context(self):
        self.ctx = context(text="Не пришла оплата PRIVATE")
        self.bot.get_chat.return_value.username = "publicgroup"
        self.assertEqual(await self.route.route(41), "fallback")
        self.bot.send_message.assert_not_awaited()
        self.notice.assert_awaited_once()

    async def test_unavailable_group_falls_back_and_claim_replay_does_not_send(self):
        self.ctx = context(text="Не пришла оплата PRIVATE")
        self.bot.send_message.side_effect = RuntimeError()
        self.assertEqual(await self.route.route(41), "fallback")
        self.notice.assert_awaited_once()
        self.db.claim_support_card.return_value = False
        self.assertEqual(await self.route.route(41), "existing")
        self.assertEqual(self.bot.send_message.await_count, 1)

    def message(self, *, uid=22, chat=-100123, topic=5, anonymous=False):
        return SimpleNamespace(chat=SimpleNamespace(id=chat, type="supergroup"), message_thread_id=topic,
                               from_user=SimpleNamespace(id=uid, is_bot=False), sender_chat=object() if anonymous else None,
                               reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=100), message_id=7),
                               text="Проверим платёж.", message_id=9, reply=AsyncMock())

    async def test_only_full_operator_authorization_allows_reply(self):
        for msg in (self.message(uid=23), self.message(chat=-100999), self.message(topic=6), self.message(anonymous=True)):
            await self.route.operator_reply(msg)
        self.platform.deliver_support_reply.assert_not_awaited()
        self.db.support_card_ticket.assert_not_awaited()
        msg = self.message()
        self.platform.deliver_support_reply.return_value = True
        await self.route.operator_reply(msg)
        self.platform.deliver_support_reply.assert_awaited_once_with(41, msg.text, author="admin", status="answered", admin_id=22,
                                                                     group_reply=(-100123, 7, 9))

    async def test_unmapped_reply_is_ignored(self):
        self.db.support_card_ticket.return_value = None
        await self.route.operator_reply(self.message())
        self.platform.deliver_support_reply.assert_not_awaited()

    async def test_close_only_in_configured_group_for_admin(self):
        cb = SimpleNamespace(message=self.message(), from_user=SimpleNamespace(id=23, is_bot=False), answer=AsyncMock())
        cb.message.edit_reply_markup = AsyncMock()
        await self.route.operator_close(cb)
        self.db.close_support_group_ticket.assert_not_awaited()
        cb.from_user.id = 22
        self.db.close_support_group_ticket.return_value = 41
        await self.route.operator_close(cb)
        self.db.close_support_group_ticket.assert_awaited_once_with(-100123, 9)


class ConfigAndSessionTests(unittest.TestCase):
    def test_group_config_and_secret_redaction(self):
        self.assertEqual(GroupConfig.from_env({"SUPPORT_GROUP_ID": "-100123", "SUPPORT_GROUP_THREAD_ID": "7"}), GroupConfig(-100123, 7))
        self.assertIsNone(GroupConfig.from_env({"SUPPORT_GROUP_ID": "123"}).chat_id)
        self.assertNotIn("123456", redact("код входа 123456"))
        self.assertNotIn("1234 5678", redact("1234 5678 9012 3456"))

    def test_state_expires_and_is_user_scoped(self):
        now = [0]
        sessions = SupportSessions(ttl=10, clock=lambda: now[0])
        sessions.set(1, 41, True)
        self.assertEqual(sessions.get(1), (41, True))
        self.assertIsNone(sessions.get(2))
        now[0] = 11
        self.assertIsNone(sessions.get(1))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class RoutingDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_mapping_owner_operator_preempts_ai_and_duplicate_update(self):
        db = Database(os.environ["TEST_DATABASE_URL"])
        rid = None
        uid = 10**12 + uuid.uuid4().int % 10**11
        chat = -int(10**12 + uuid.uuid4().int % 10**11)
        try:
            await db.init()
            rid = await db.add_support_request(uid, "ticket", "Не пришёл платёж")
            ctx = await db.support_routing_context(rid, financial=True, job_context=True)
            mid = ctx["user_message_id"]
            self.assertFalse(await db.request_support_operator(rid, uid + 1, reopen=True))
            self.assertTrue(await db.request_support_operator(rid, uid, reopen=True))
            await db.save_ai_triage(rid, "howto", False, "Ответ")
            self.assertFalse(await db.add_support_reply(rid, "ai", "Ответ", "auto"))
            self.assertTrue(await db.claim_support_card(rid, mid, chat))
            self.assertFalse(await db.claim_support_card(rid, mid, chat))
            await db.finish_support_card(rid, mid, chat, 7)
            self.assertEqual(await db.support_card_ticket(chat, 7), rid)
            self.assertIsNone(await db.support_card_ticket(chat-1, 7))
            self.assertFalse(await db.add_support_reply(rid, "admin", "Чужая карточка", "answered", 22, group_reply=(chat, 8, 9)))
            self.assertEqual(await db.add_support_reply(rid, "admin", "Ответ", "answered", 22, group_reply=(chat, 7, 10)), uid)
            self.assertFalse(await db.add_support_reply(rid, "admin", "Повтор", "answered", 22, group_reply=(chat, 7, 10)))
            self.assertEqual(await db.close_support_group_ticket(chat, 7), rid)
            self.assertFalse(await db.add_support_reply(rid, "admin", "После закрытия", "answered", 22, group_reply=(chat, 7, 11)))
        finally:
            if rid is not None:
                await db.set_support_status(rid, "done")
                await db.delete_support_request(rid)
            await db.close()
