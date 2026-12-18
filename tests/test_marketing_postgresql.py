"""Integration tests isolated in a rolled-back schema, never the existing app tables."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from marketing.schema import STATEMENTS
from marketing.store import Conflict, MarketingStore


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL TEST_DATABASE_URL")
class MarketingPostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(os.environ["TEST_DATABASE_URL"])
        if url.database != "gptstudio_test" or url.username != "gptstudio_ci":
            self.fail("Refusing to use a non-test database")
        self.engine = create_async_engine(url)
        self.addAsyncCleanup(self.engine.dispose)
        self.conn = await self.engine.connect()
        self.addAsyncCleanup(self.conn.close)
        self.tx = await self.conn.begin()
        self.addAsyncCleanup(self.tx.rollback)
        self.assertEqual(tuple((await self.conn.execute(text("SELECT current_database(), current_user"))).one()),
                         ("gptstudio_test", "gptstudio_ci"))
        schema = "marketing_test_" + uuid4().hex
        await self.conn.execute(text(f"CREATE SCHEMA {schema}"))
        await self.conn.execute(text(f"SET LOCAL search_path TO {schema}, pg_catalog"))
        await self.conn.execute(text("CREATE TABLE users(user_id BIGINT PRIMARY KEY)"))
        await self.conn.execute(text("INSERT INTO users VALUES (7), (8)"))
        for statement in STATEMENTS:
            await self.conn.execute(text(statement))
        self.store = MarketingStore()
        self.campaign = await self.store.create_campaign(self.conn, 7, "Новый год")
        self.data = {"campaign_id": str(self.campaign["id"]), "platform_name": "Канал",
                     "utm_source": "telegram", "utm_medium": "paid", "spend_kopecks": 150000}
        self.placement = await self.store.create_placement(self.conn, 7, self.data)

    async def test_placement_history_and_optimistic_version(self):
        pid = self.placement["id"]
        updated = await self.store.update_placement(self.conn, 7, pid, 1, dict(self.data, actual_views=0))
        self.assertEqual(updated["actual_views"], 0)
        self.assertEqual(updated["version"], 2)
        with self.assertRaises(Conflict):
            await self.store.update_placement(self.conn, 7, pid, 1, self.data)
        with self.assertRaises(ValueError):
            await self.store.update_placement(self.conn, 7, pid, 2, dict(self.data, utm_source="vk"))
        count = (await self.conn.execute(text("SELECT count(*) FROM marketing_changes"))).scalar_one()
        self.assertEqual(count, 3)

    async def test_clicks_separate_platforms_and_anonymization(self):
        pid, browser = self.placement["id"], uuid4()
        click = await self.store.record_click(self.conn, pid, "bot", browser)
        await self.store.record_click(self.conn, pid, "web", browser)
        suspect = await self.store.record_click(self.conn, pid, "bot", None, True)
        self.assertIsNotNone(await self.store.verified_click(self.conn, click["id"], "bot"))
        self.assertIsNone(await self.store.verified_click(self.conn, click["id"], "web"))
        self.assertIsNone(await self.store.verified_click(self.conn, suspect["id"], "bot"))
        now = datetime.now(timezone.utc)
        counts = await self.store.click_totals(self.conn, pid, now - timedelta(days=1), now + timedelta(days=1))
        self.assertEqual(counts["raw_clicks"], 3)
        self.assertEqual(counts["eligible_clicks"], 2)
        self.assertEqual(counts["observed_browsers"], 1)
        self.assertEqual(counts["suspicious_clicks"], 1)
        await self.conn.execute(text("UPDATE marketing_clicks SET occurred_at=now()-interval '31 days' WHERE id=:id"), {"id": click["id"]})
        await self.store.anonymize_expired_visitors(self.conn)
        self.assertIsNone(await self.store.verified_click(self.conn, click["id"], "bot"))
        row = (await self.conn.execute(text("SELECT browser_id FROM marketing_clicks WHERE id=:id"), {"id": click["id"]})).one()
        self.assertIsNone(row[0])

    async def test_idempotent_confirmed_event_across_platforms(self):
        event = dict(event_type="topup_completed", operation_key="ledger:123", platform="bot",
                     occurred_at=datetime.now(timezone.utc), user_id=7, placement_id=self.placement["id"])
        self.assertTrue(await self.store.record_event(self.conn, **event))
        self.assertFalse(await self.store.record_event(self.conn, **dict(event, platform="web")))
        with self.assertRaises(ValueError):
            await self.store.record_event(self.conn, **dict(event, user_id=None))
        with self.assertRaises(ValueError):
            await self.store.record_event(self.conn, **dict(event, event_type="first_payment"))
        count = (await self.conn.execute(text("SELECT count(*) FROM marketing_events"))).scalar_one()
        self.assertEqual(count, 1)
