"""Web chat dialog endpoints: owner-only access, CSRF on writes, no foreign data (SQL itself needs PostgreSQL)."""
import unittest
from datetime import datetime, timedelta, timezone

import web_platform
from test_sprint6 import ORIGIN, FakeDB, PlatformCase

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


class ChatDB(FakeDB):
    """Mirrors the ownership rules of the Database.*dialog* methods."""

    def __init__(self):
        super().__init__()
        self.dialogs, self.current, self.next_dialog = {}, {}, 100

    def add(self, uid, *pairs):
        self.next_dialog += 1
        rows = [{"id": self.next_dialog * 10 + i, "role": "user" if i % 2 == 0 else "assistant", "content": text,
                 "created_at": T0 + timedelta(minutes=i)} for i, text in enumerate(pairs)]
        self.dialogs[self.next_dialog] = (uid, rows)
        return self.next_dialog

    async def list_dialogs(self, uid, limit=50):
        out = [{"id": did, "created_at": T0, "first_prompt": rows[0]["content"], "total": len(rows), "last_at": rows[-1]["created_at"]}
               for did, (owner, rows) in self.dialogs.items() if owner == uid and rows]
        return out, self.current.get(uid)

    async def dialog_messages(self, uid, did, limit=200):
        owner, rows = self.dialogs.get(did, (None, None))
        return rows if owner == uid else None

    async def activate_dialog(self, uid, did):
        if self.dialogs.get(did, (None,))[0] != uid:
            return False
        self.current[uid] = did
        return True

    async def fresh_dialog(self, uid):
        self.next_dialog += 1
        self.dialogs[self.next_dialog] = (uid, [])
        self.current[uid] = self.next_dialog
        return self.next_dialog


class ChatCase(PlatformCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = ChatDB
        self.db.dialogs, self.db.current, self.db.next_dialog = {}, {}, 100

    async def uid(self):
        await self.login()
        return next(iter(self.db.sessions.values()))

    async def post(self, path):
        return await self.client.post(path, json={}, headers={**ORIGIN, "X-CSRF-Token": await self.csrf()})


class GuestTests(ChatCase):
    async def test_every_endpoint_requires_a_session(self):
        self.assertEqual((await self.client.get("/api/web/dialogs")).status, 401)
        self.assertEqual((await self.client.get("/api/web/dialogs/101/messages")).status, 401)
        self.assertEqual((await self.client.post("/api/web/dialogs", json={}, headers=ORIGIN)).status, 401)
        self.assertEqual((await self.client.post("/api/web/dialogs/101/select", json={}, headers=ORIGIN)).status, 401)


class ListTests(ChatCase):
    async def test_lists_only_own_dialogs_and_marks_current(self):
        uid = await self.uid()
        mine = self.db.add(uid, "  Привет,\n мир ", "Здравствуйте")
        self.db.add(uid + 1, "чужой секрет", "ответ")
        self.db.current[uid] = mine
        resp = await self.client.get("/api/web/dialogs")
        body = await resp.json()
        self.assertEqual((resp.status, resp.headers["Cache-Control"]), (200, "no-store"))
        self.assertEqual(body["current"], str(mine))
        self.assertEqual([(x["id"], x["title"], x["count"]) for x in body["items"]], [(str(mine), "Привет, мир", 2)])
        self.assertNotIn("секрет", str(body))

    async def test_long_titles_are_truncated(self):
        uid = await self.uid()
        self.db.add(uid, "я" * 500, "ok")
        self.assertEqual(len((await (await self.client.get("/api/web/dialogs")).json())["items"][0]["title"]), 80)

    def test_public_helpers_expose_only_display_fields(self):
        row = {"id": 5, "role": "user", "content": "hi", "created_at": T0, "dialog_id": 9, "kind": "ai"}
        self.assertEqual(set(web_platform.public_message(row)), {"id", "role", "content", "model", "created_at"})


class MessagesTests(ChatCase):
    async def test_own_dialog_messages_are_returned_in_order(self):
        uid = await self.uid()
        did = self.db.add(uid, "вопрос", "ответ")
        body = await (await self.client.get(f"/api/web/dialogs/{did}/messages")).json()
        self.assertEqual([(m["role"], m["content"]) for m in body["items"]], [("user", "вопрос"), ("assistant", "ответ")])

    async def test_foreign_unknown_and_malformed_ids_are_404(self):
        uid = await self.uid()
        foreign = self.db.add(uid + 1, "чужой", "ответ")
        for did in (foreign, 999, "abc", "-1", "9" * 30):
            resp = await self.client.get(f"/api/web/dialogs/{did}/messages")
            self.assertEqual(resp.status, 404, did)
            self.assertNotIn("чужой", await resp.text())


class WriteTests(ChatCase):
    async def test_select_switches_current_dialog(self):
        uid = await self.uid()
        did = self.db.add(uid, "a", "b")
        resp = await self.post(f"/api/web/dialogs/{did}/select")
        self.assertEqual((resp.status, (await resp.json())["current"]), (200, str(did)))
        self.assertEqual(self.db.current[uid], did)

    async def test_select_foreign_dialog_is_404_and_changes_nothing(self):
        uid = await self.uid()
        foreign = self.db.add(uid + 1, "a", "b")
        self.assertEqual((await self.post(f"/api/web/dialogs/{foreign}/select")).status, 404)
        self.assertEqual((await self.post("/api/web/dialogs/zzz/select")).status, 404)
        self.assertNotIn(uid, self.db.current)

    async def test_writes_need_csrf_and_same_origin(self):
        uid = await self.uid()
        did = self.db.add(uid, "a", "b")
        for path in ("/api/web/dialogs", f"/api/web/dialogs/{did}/select"):
            self.assertEqual((await self.client.post(path, json={}, headers=ORIGIN)).status, 403)  # no CSRF header
            self.assertEqual((await self.client.post(path, json={}, headers={"Origin": "https://evil.example", "X-CSRF-Token": await self.csrf()})).status, 403)
        self.assertNotIn(uid, self.db.current)
        self.assertEqual(len(self.db.dialogs), 1)

    async def test_new_chat_creates_empty_current_dialog(self):
        uid = await self.uid()
        resp = await self.post("/api/web/dialogs")
        body = await resp.json()
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.db.current[uid], int(body["current"]))
        self.assertEqual((await (await self.client.get("/api/web/dialogs")).json())["items"], [])  # empty dialogs are not listed


if __name__ == "__main__":
    unittest.main()
