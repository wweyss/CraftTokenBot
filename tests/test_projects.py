"""«Проекты»: валидация, курсор, миграция, маршруты и (при TEST_DATABASE_URL) изоляция владельцев на одноразовой PostgreSQL."""
import importlib.util
import inspect
import os
import unittest
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import projects
import web_platform

ROOT = Path(__file__).resolve().parent.parent


class ValidationTests(unittest.TestCase):
    def test_limits_enforced_on_the_server(self):
        self.assertEqual(projects.clean({"title": " Мой проект ", "icon": "📁", "description": "d"}), ("Мой проект", "📁", "d"))
        self.assertEqual(projects.clean({"title": "x"}), ("x", "", ""))
        for bad in ({"title": ""}, {"title": "  "}, {"title": "x" * 61}, {"title": "a", "icon": "x" * 9}, {"title": "a", "description": "x" * 301},
                    {"title": 5}, {"title": "a", "icon": 1}, [], None):
            with self.assertRaises(projects.ProjectError):
                projects.clean(bad)

    def test_assign_parsing(self):
        job = str(uuid.uuid4())
        self.assertEqual(projects.parse_assign({"kind": "job", "ids": [job, job.upper()], "project_id": "7"}), ("job", [job], 7))
        self.assertEqual(projects.parse_assign({"kind": "dialog", "ids": [1, "2"], "project_id": None}), ("dialog", [1, 2], None))
        self.assertEqual(projects.parse_assign({"kind": "dialog", "ids": [1], "project_id": 0})[2], None)
        for bad in ({"kind": "x", "ids": [1]}, {"kind": "dialog", "ids": []}, {"kind": "dialog", "ids": "1"}, {"kind": "dialog", "ids": [True]},
                    {"kind": "dialog", "ids": ["1; DROP"]}, {"kind": "job", "ids": ["nope"]}, {"kind": "dialog", "ids": list(range(101))},
                    {"kind": "dialog", "ids": [1], "project_id": "1;2"}, {"kind": "dialog", "ids": [1], "project_id": True}, [], None):
            with self.assertRaises(projects.ProjectError, msg=bad):
                projects.parse_assign(bad)

    def test_cursor_roundtrip_and_rejects_garbage(self):
        ts = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
        for key in ("chat:12", f"job:{uuid.uuid4()}"):
            self.assertEqual(projects.decode_cursor(projects.encode_cursor(ts, key)), (ts.isoformat(), key))
        for bad in ("", "!!", projects.encode_cursor(ts, "x:1"), projects.encode_cursor(ts, "job:1; DROP"), "bm9wZQ"):
            self.assertIsNone(projects.decode_cursor(bad))


class MigrationAndSqlTests(unittest.TestCase):
    def test_migration_is_additive_reversible_and_never_touches_user_id(self):
        spec = importlib.util.spec_from_file_location("m0045", ROOT / "migrations/versions/0045_projects.py")
        mod = importlib.util.module_from_spec(spec)
        calls = []
        import alembic
        original = alembic.op
        alembic.op = SimpleNamespace(execute=calls.append)
        try:
            spec.loader.exec_module(mod)
            mod.op = alembic.op
            mod.upgrade(); up = list(calls); calls.clear(); mod.downgrade(); down = list(calls)
        finally:
            alembic.op = original
        self.assertEqual((mod.revision, mod.down_revision), ("0045_projects", "0044_chat_roles_style_ref"))
        text = "\n".join(up)
        self.assertEqual(text.count("ON DELETE SET NULL"), 2)
        self.assertIn("project_id BIGINT REFERENCES projects(id) ON DELETE SET NULL", text)
        self.assertNotIn("NOT NULL REFERENCES projects", text)
        self.assertNotIn("SET NULL (", text)
        self.assertNotIn("UPDATE ", text + "".join(down))
        self.assertIn("DROP TABLE IF EXISTS projects", "\n".join(down))
        self.assertEqual(sum("DROP COLUMN" in d for d in down), 2)

    def test_assign_and_delete_touch_only_project_id(self):
        src = inspect.getsource(projects.ProjectStore.assign)
        updates = [line.strip() for line in src.splitlines() if '"UPDATE ' in line]
        self.assertEqual(len(updates), 3)
        for line in updates[:2]:   # dialogs / generation_jobs: only project_id changes, owner enforced
            self.assertIn("SET project_id=:p WHERE user_id=:u", line)
            for forbidden in ("ledger", "wallet", "updated_at", "charged", "status", "SET user_id"):
                self.assertNotIn(forbidden, line)
        self.assertEqual(updates[2].count("updated_at"), 1)   # only the project's own timestamp

    def test_routes_registered(self):
        added = []
        app = SimpleNamespace(router=SimpleNamespace(add_route=lambda *a, **k: added.append(a[:2])), __setitem__=lambda *a: None)
        platform = web_platform.WebPlatform.__new__(web_platform.WebPlatform)
        platform.config = SimpleNamespace(warnings=lambda: [], base_url="x")
        try:
            platform.install(type("A", (dict,), {"router": app.router})())
        except Exception:
            pass
        for route in (("GET", "/api/projects"), ("POST", "/api/projects"), ("POST", "/api/projects/assign"), ("PUT", "/api/projects/{pid}"),
                      ("DELETE", "/api/projects/{pid}"), ("GET", "/api/projects/{pid}/feed")):
            self.assertIn(route, added)


class FakeRequest:
    def __init__(self, body=None, query=None, match=None):
        self.body, self.query, self.match_info, self.headers, self.content_length = body, query or {}, match or {}, {}, 10

    async def json(self):
        return self.body


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    def platform(self, uid=7, writes=True):
        p = web_platform.WebPlatform.__new__(web_platform.WebPlatform)
        async def session(request):
            return uid, "tok"
        p.session, p.writes_ok = session, lambda request, token=None: writes
        p.projects = SimpleNamespace(calls=[])
        return p

    async def test_anonymous_and_csrf_rejected_before_any_store_call(self):
        anon = self.platform(uid=None)
        for handler in (anon.projects_list, anon.projects_save, anon.projects_delete, anon.projects_assign, anon.projects_feed):
            self.assertEqual((await handler(FakeRequest({}, match={"pid": "1"}))).status, 401)
        bad = self.platform(writes=False)
        for handler in (bad.projects_save, bad.projects_delete, bad.projects_assign):
            self.assertEqual((await handler(FakeRequest({"title": "a"}, match={"pid": "1"}))).status, 403)

    async def test_assign_to_foreign_project_is_404_and_bad_input_400(self):
        p = self.platform()
        async def assign(uid, kind, ids, pid):
            return None
        p.projects.assign = assign
        ok = {"kind": "dialog", "ids": [1], "project_id": 99}
        self.assertEqual((await p.projects_assign(FakeRequest(ok))).status, 404)
        self.assertEqual((await p.projects_assign(FakeRequest({"kind": "x"}))).status, 400)
        self.assertEqual((await p.projects_delete(FakeRequest(match={"pid": "abc"}))).status, 404)
        self.assertEqual((await p.projects_feed(FakeRequest(match={"pid": "abc"}))).status, 404)
        self.assertEqual((await p.projects_feed(FakeRequest(query={"cursor": "zz"}, match={"pid": "1"}))).status, 400)
        self.assertEqual((await p.projects_feed(FakeRequest(query={"kind": "text"}, match={"pid": "1"}))).status, 400)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL TEST_DATABASE_URL")
class ProjectsPostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy.engine import make_url
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy import text
        url = make_url(os.environ["TEST_DATABASE_URL"])
        if url.database != "gptstudio_test" or url.username != "gptstudio_ci":
            self.fail("Refusing to use a non-test database")
        self.engine = create_async_engine(url)
        self.addAsyncCleanup(self.engine.dispose)
        self.conn = await self.engine.connect()
        self.addAsyncCleanup(self.conn.close)
        tx = await self.conn.begin()
        self.addAsyncCleanup(tx.rollback)
        schema = "projects_test_" + uuid.uuid4().hex
        for sql in (f"CREATE SCHEMA {schema}", f"SET LOCAL search_path TO {schema}, pg_catalog",
                    "CREATE TABLE users(user_id BIGINT PRIMARY KEY, history_retention TEXT)",
                    "INSERT INTO users(user_id) VALUES (7), (8)",
                    "CREATE TABLE dialogs(id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(user_id), created_at TIMESTAMPTZ NOT NULL DEFAULT now(), hidden_at TIMESTAMPTZ)",
                    "CREATE TABLE messages(id BIGSERIAL PRIMARY KEY, dialog_id BIGINT NOT NULL REFERENCES dialogs(id), role TEXT, content TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now())",
                    """CREATE TABLE generation_jobs(id UUID PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(user_id), action TEXT, model_slot TEXT, actual_model TEXT,
                       prompt TEXT DEFAULT '', status TEXT, charged_credits BIGINT, refunded BOOLEAN DEFAULT FALSE, result JSONB, error TEXT,
                       created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), trend_status TEXT, hidden_at TIMESTAMPTZ)"""):
            await self.conn.execute(text(sql))
        spec = importlib.util.spec_from_file_location("m0045", ROOT / "migrations/versions/0045_projects.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.op = SimpleNamespace(execute=lambda sql: self.conn.sync_connection.execute(text(sql)))
        await self.conn.run_sync(lambda c: mod.upgrade())
        conn = self.conn

        class Engine:
            @asynccontextmanager
            async def begin(self):
                yield conn

            @asynccontextmanager
            async def connect(self):
                yield conn
        import models_catalog as mc
        self.image = next(k for k, s in mc.ALL.items() if s.kind == "image")
        self.video = next(k for k, s in mc.ALL.items() if s.kind == "video")
        db = SimpleNamespace(engine=Engine(), HISTORY_COLUMNS="id, action, model_slot, actual_model, prompt, status, charged_credits, refunded, result, error, created_at, trend_status")
        async def retention(c, uid):
            return 90 * 86400
        db._retention_secs = retention
        self.store = projects.ProjectStore(db)
        self.text = text

    async def scalar(self, sql, **kw):
        return (await self.conn.execute(self.text(sql), kw)).scalar_one()

    async def job(self, uid, slot, action="generate"):
        jid = str(uuid.uuid4())
        await self.conn.execute(self.text("INSERT INTO generation_jobs(id,user_id,action,model_slot,status,charged_credits) VALUES (CAST(:i AS UUID),:u,:a,:s,'succeeded',5)"),
                                {"i": jid, "u": uid, "a": action, "s": slot})
        return jid

    async def dialog(self, uid, text="hi"):
        d = await self.scalar("INSERT INTO dialogs(user_id) VALUES (:u) RETURNING id", u=uid)
        await self.conn.execute(self.text("INSERT INTO messages(dialog_id,role,content) VALUES (:d,'user',:c)"), {"d": d, "c": text})
        return d

    async def test_ownership_isolation_feed_and_delete(self):
        mine = (await self.store.save(7, None, "Мой", "📁", ""))["id"]
        theirs = (await self.store.save(8, None, "Чужой", "", ""))["id"]
        d1, d2 = await self.dialog(7), await self.dialog(8)
        j_img, j_vid, j_foreign = await self.job(7, self.image), await self.job(7, self.video), await self.job(8, self.image)
        # a foreign / missing project never receives anything
        self.assertIsNone(await self.store.assign(7, "dialog", [d1], theirs))
        self.assertIsNone(await self.store.assign(7, "dialog", [d1], 999999))
        # foreign items are silently not moved
        self.assertEqual(await self.store.assign(7, "dialog", [d1, d2], mine), 1)
        self.assertEqual(await self.store.assign(7, "job", [j_img, j_vid, j_foreign], mine), 2)
        self.assertEqual(await self.scalar("SELECT project_id FROM dialogs WHERE id=:d", d=d2), None)
        self.assertEqual(await self.scalar("SELECT project_id FROM generation_jobs WHERE id=CAST(:j AS UUID)", j=j_foreign), None)
        self.assertEqual(await self.scalar("SELECT 1 FROM generation_jobs WHERE id=CAST(:j AS UUID) AND updated_at=created_at", j=j_img), 1)
        # counts and feed
        counts = (await self.store.list(7))[0]
        self.assertEqual((counts["chats"], counts["images"], counts["videos"], counts["audios"]), (1, 1, 1, 0))
        self.assertEqual([p["id"] for p in await self.store.list(8)], [theirs])
        items, more = await self.store.feed(7, mine, limit=2)
        self.assertEqual((len(items), more), (2, True))
        rest, more2 = await self.store.feed(7, mine, limit=2, cursor=projects.decode_cursor(projects.encode_cursor(items[-1]["ts"], items[-1]["key"])))
        self.assertEqual(len(items) + len(rest), 3)
        self.assertFalse(more2)
        self.assertEqual({i["kind"] for i in items + rest}, {"chat", "image", "video"})
        self.assertEqual([i["kind"] for i in (await self.store.feed(7, mine, kind="video"))[0]], ["video"])
        self.assertIsNone(await self.store.feed(7, theirs))
        self.assertIsNone(await self.store.feed(8, mine))
        # foreign user cannot edit / delete
        self.assertIsNone(await self.store.save(8, int(mine), "x", "", ""))
        self.assertFalse(await self.store.delete(8, int(mine)))
        # delete: items stay, only project_id becomes NULL; owner and billing untouched
        self.assertTrue(await self.store.delete(7, int(mine)))
        self.assertEqual(await self.scalar("SELECT COUNT(*) FROM dialogs WHERE id=:d AND project_id IS NULL AND user_id=7", d=d1), 1)
        self.assertEqual(await self.scalar("SELECT COUNT(*) FROM generation_jobs WHERE user_id=7 AND project_id IS NULL AND charged_credits=5 AND status='succeeded'"), 2)

    async def test_limit_and_unassign(self):
        for i in range(projects.LIMIT):
            self.assertIsInstance(await self.store.save(7, None, f"p{i}", "", ""), dict)
        self.assertEqual(await self.store.save(7, None, "extra", "", ""), "limit")
        pid = (await self.store.list(7))[0]["id"]
        d = await self.dialog(7)
        self.assertEqual(await self.store.assign(7, "dialog", [d], pid), 1)
        self.assertEqual(await self.store.assign(7, "dialog", [d], None), 1)
        self.assertEqual(await self.store.assign(7, "dialog", [d], None), 0)


if __name__ == "__main__":
    unittest.main()
