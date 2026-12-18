import json
import os
import secrets
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from datetime import datetime, timezone

from ai_provider import _read_chat_stream, UnknownOutcome
from web_platform import public_message


async def events(*chunks):
    yield b": keepalive\n"
    for chunk in chunks:
        data = chunk if isinstance(chunk, bytes) else json.dumps(chunk).encode()
        yield b"data: " + data + b"\n\n"


def part(finish=None, **delta):
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_answer_and_final_usage(self):
        seen = []
        data = await _read_chat_stream(events(
            part(reasoning="Сначала ", reasoning_details=[{"text": "duplicate"}]),
            part(reasoning_details=[{"type": "reasoning.encrypted", "data": "private"},
                                    {"summary": "проверим"}]),
            part(content="От"), part("length", content="вет"),
            {"choices": [], "usage": {"cost": 0.01}}, b"[DONE]"), seen.append)
        self.assertEqual(seen, ["Сначала ", "Сначала проверим"])
        self.assertEqual(data["choices"][0]["message"], {"content": "Ответ", "reasoning": seen[-1]})
        self.assertEqual(data["choices"][0]["finish_reason"], "length")
        self.assertEqual(data["usage"]["cost"], 0.01)

    async def test_dropped_or_failed_stream_never_becomes_a_completed_answer(self):
        for chunk in [b"bad json", b"[DONE]", {"error": {"code": 500}}, part("error"), part("stop")]:
            with self.assertRaises(UnknownOutcome):
                await _read_chat_stream(events(part(content="partial"), chunk), lambda _: None)

    async def test_visible_text_is_published_incrementally_without_reasoning_callback(self):
        texts = []
        data = await _read_chat_stream(events(part(content="При"), part(content="вет"), part("stop"), b"[DONE]"), None, texts.append)
        self.assertEqual(texts, ["При", "Привет"])
        self.assertEqual(data["choices"][0]["message"]["content"], "Привет")

    async def test_cap(self):
        seen = []
        await _read_chat_stream(events(part(reasoning="x" * 25000), part("stop", content="ok"), b"[DONE]"), seen.append)
        self.assertEqual(len(seen[-1]), 20000)

    def test_only_assistant_explanations_are_returned(self):
        row = dict(id=1, role="assistant", content="ok", created_at=datetime.now(timezone.utc))
        self.assertNotIn("reasoning", public_message(row))
        row["reasoning"] = "summary"
        self.assertEqual(public_message(row)["reasoning"], "summary")
        row["role"] = "user"
        self.assertNotIn("reasoning", public_message(row))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class DialogTests(unittest.IsolatedAsyncioTestCase):
    async def test_roundtrip_and_owner_isolation(self):
        from database import Database
        db = Database(os.environ["TEST_DATABASE_URL"])
        self.addAsyncCleanup(db.close)
        await db.init()
        uid = 10**12 + secrets.randbelow(10**11)
        # One uncommitted connection rolls all fixtures back on close.
        async with db.engine.connect() as conn:
            @asynccontextmanager
            async def scoped():
                yield conn

            with patch.object(db, "engine", SimpleNamespace(begin=scoped, connect=scoped)):
                await db.ensure_user(uid, "test_dialog")
                await db.ensure_user(uid + 1, "other_user")
                did = await db.new_dialog(uid)
                await db.save_exchange(uid, "question", "answer", kind="ai", reasoning="explanation")
                user, assistant = await db.dialog_messages(uid, did)
                self.assertIsNone(user["reasoning"])
                self.assertEqual(public_message(assistant)["reasoning"], "explanation")
                self.assertIsNone(await db.dialog_messages(uid + 1, did))
                self.assertFalse(await db.hide_dialog(uid + 1, did))
                self.assertTrue(await db.hide_dialog(uid, did))
                self.assertIsNone(await db.dialog_messages(uid, did))
