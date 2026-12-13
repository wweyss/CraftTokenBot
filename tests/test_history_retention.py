"""History retention: period validation, manual clear (soft-hide), 30-day ceiling, endpoint auth/CSRF, and migration shape."""
import re
import unittest
from pathlib import Path

import database
from test_sprint6 import ORIGIN, FakeDB, PlatformCase

ROOT = Path(__file__).resolve().parent.parent


class RetentionDB(FakeDB):
    def __init__(self):
        super().__init__()
        self.retention, self.cleared = {}, []

    async def history_retention(self, uid):
        return self.retention.get(uid, "30d")

    async def set_history_retention(self, uid, value):
        if value not in database.HISTORY_RETENTION_SECONDS:
            return False
        self.retention[uid] = value
        return True

    async def hide_history(self, uid):
        self.cleared.append(uid)
        return 0, 0


class RetentionUnits(unittest.TestCase):
    def test_periods(self):
        self.assertEqual({k: database.retention_seconds(k) for k in ("1h", "24h", "7d", "30d")},
                         {"1h": 3600, "24h": 86400, "7d": 604800, "30d": 2592000})

    def test_unknown_or_missing_falls_back_to_30_days_ceiling(self):
        for bad in (None, "", "90d", "forever", "1H"):
            self.assertEqual(database.retention_seconds(bad), 30 * 86400)
        self.assertEqual(database.DEFAULT_RETENTION, "30d")
        self.assertLessEqual(max(database.HISTORY_RETENTION_SECONDS.values()), database.MAX_RETENTION_SECONDS)

    def test_sql_filters_hidden_and_old_rows_without_delete(self):
        src = (ROOT / "database.py").read_text(encoding="utf-8")
        for name in ("list_generations", "get_generation", "list_dialogs", "dialog_messages"):
            body = src.split(f"async def {name}", 1)[1].split("    async def ", 1)[0]
            self.assertIn("hidden_at IS NULL", body, name)
        sweep = src.split("async def hide_expired_history", 1)[1].split("    async def ", 1)[0]
        self.assertIn("LEAST(", sweep)
        self.assertNotIn("DELETE", sweep)
        manual = src.split("async def hide_history", 1)[1].split("    async def ", 1)[0]
        self.assertNotIn("DELETE", manual)
        self.assertNotIn("ledger", manual)
        self.assertNotIn("wallets", manual)

    def test_migration_is_additive_and_chained(self):
        text = (ROOT / "migrations/versions/0012_history_retention.py").read_text(encoding="utf-8")
        self.assertIn('down_revision = "0011_message_model"', text)
        self.assertNotRegex(text, r"(?i)\bDELETE\b|\bTRUNCATE\b|DROP TABLE")
        for needle in ("history_retention", "'1h','24h','7d','30d'", "generation_jobs ADD COLUMN IF NOT EXISTS hidden_at", "dialogs ADD COLUMN IF NOT EXISTS hidden_at"):
            self.assertIn(needle, text)


class RetentionApi(PlatformCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = RetentionDB
        self.db.retention, self.db.cleared = {}, []

    async def post(self, path, body):
        return await self.client.post(path, json=body, headers={**ORIGIN, "X-CSRF-Token": await self.csrf()})

    async def test_requires_login(self):
        self.assertEqual((await self.client.get("/api/history/settings")).status, 401)
        self.assertEqual((await self.client.post("/api/history/clear", json={}, headers=ORIGIN)).status, 401)

    async def test_save_valid_and_reject_invalid_periods(self):
        await self.login()
        for value in ("1h", "24h", "7d", "30d"):
            r = await self.post("/api/history/settings", {"history_retention": value})
            self.assertEqual((r.status, (await r.json())["history_retention"]), (200, value))
        for bad in ("90d", "", None, 7, "1H"):
            self.assertEqual((await self.post("/api/history/settings", {"history_retention": bad})).status, 400)
        self.assertEqual((await (await self.client.get("/api/history/settings")).json())["history_retention"], "30d")

    async def test_writes_need_csrf(self):
        await self.login()
        self.assertEqual((await self.client.post("/api/history/settings", json={"history_retention": "1h"}, headers=ORIGIN)).status, 403)
        self.assertEqual((await self.client.post("/api/history/clear", json={}, headers=ORIGIN)).status, 403)
        self.assertEqual(self.db.cleared, [])

    async def test_manual_clear_hides_only_own_history(self):
        await self.login()
        r = await self.post("/api/history/clear", {})
        self.assertEqual(r.status, 200)
        self.assertEqual(len(self.db.cleared), 1)


if __name__ == "__main__":
    unittest.main()
