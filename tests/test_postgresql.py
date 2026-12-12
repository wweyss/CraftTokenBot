"""Destructive test fixtures are restricted to the disposable CI database."""
import asyncio
import os
import unittest
from decimal import Decimal

from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from database import Database, query


class PostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = os.environ.get("TEST_DATABASE_URL", "")
        if not url:
            self.fail("Set TEST_DATABASE_URL to the disposable PostgreSQL test database")
        parsed = make_url(url)
        if parsed.database != "gptstudio_test" or parsed.username != "gptstudio_ci":
            self.fail("Refusing to reset a non-test database")
        self.db = Database(url)
        self.addAsyncCleanup(self.db.close)
        await self.db.init()
        async with self.db.engine.begin() as conn:
            actual = (await query(conn, "SELECT current_database(), current_user")).one()
            if tuple(actual) != ("gptstudio_test", "gptstudio_ci"):
                self.fail("Unexpected test database or role")
            await query(conn, """
                TRUNCATE messages, preferences, dialogs, image_retry, image_trial,
                ai_attempts, ledger, wallets, users RESTART IDENTITY
            """)

    async def test_registration_is_idempotent_under_concurrency(self):
        balances = await asyncio.gather(*(self.db.ensure_user(123, "test") for _ in range(10)))
        self.assertEqual(balances, [50] * 10)
        rows = await self.db.ledger(123)
        self.assertEqual([r["amount"] for r in rows], [50])

    async def test_concurrent_debits_never_overdraw(self):
        await self.db.ensure_user(123, "test")
        results = await asyncio.gather(*(self.db.change_balance(123, -20, "test") for _ in range(10)))
        self.assertEqual(sum(results), 2)
        self.assertEqual(await self.db.ensure_user(123, "test"), 10)
        self.assertEqual(sum(r["amount"] for r in await self.db.ledger(123)), 10)

    async def test_balance_and_ledger_rollback_together(self):
        await self.db.ensure_user(123, "test")
        with self.assertRaises(IntegrityError):
            await self.db.change_balance(123, -10, None)
        self.assertEqual(await self.db.ensure_user(123, "test"), 50)
        self.assertEqual(len(await self.db.ledger(123)), 1)

    async def test_model_switch_requires_new_consent(self):
        await self.db.ensure_user(123, "test")
        await self.db.set_ai_enabled(123, True)
        await self.db.save_exchange(123, "old prompt", "old reply", kind="ai")
        self.assertTrue(await self.db.select_model(123, "claude"))
        self.assertFalse(await self.db.ai_enabled(123))
        self.assertEqual(await self.db.model_slot(123), "claude")
        self.assertEqual(await self.db.ai_context(123), [])
        self.assertEqual(await self.db.ensure_user(123, "test"), 50)
        self.assertFalse(await self.db.select_model(123, "claude"))
        await self.db.set_ai_enabled(123, True)
        self.assertTrue(await self.db.select_model(123, "primary"))
        self.assertFalse(await self.db.ai_enabled(123))

    async def test_history_preferences_and_user_isolation(self):
        for uid in (123, 456):
            await self.db.ensure_user(uid, "test")
        await self.db.set_section(123, "chat")
        await self.db.set_mode(123, "creative")
        self.assertEqual(await self.db.section(123), "chat")
        self.assertEqual(await self.db.mode(123), "creative")
        await self.db.save_exchange(123, "a", "b", kind="ai")
        await self.db.save_exchange(456, "private", "reply", kind="ai")
        self.assertEqual(await self.db.profile_stats(123), {"dialogs": 1, "requests": 1})
        self.assertEqual([r["content"] for r in await self.db.ai_context(123)], ["a", "b"])
        self.assertEqual([r["content"] for r in await self.db.recent_prompts(123)], ["a"])
        await self.db.clear_history(123)
        self.assertEqual(await self.db.profile_stats(123), {"dialogs": 0, "requests": 0})
        self.assertEqual(await self.db.profile_stats(456), {"dialogs": 1, "requests": 1})

    async def test_global_and_per_user_quotas_under_concurrency(self):
        for uid in (123, 456, 789):
            await self.db.ensure_user(uid, "test")
        results = await asyncio.gather(*(self._reserved(uid)
                                         for uid in (123, 456, 789) for _ in range(5)))
        self.assertEqual(sum(results), 4)
        self.assertTrue(all(sum(results[i:i+5]) <= 2 for i in (0, 5, 10)))

    async def test_only_one_image_attempt_and_one_explicit_retry(self):
        await self.db.ensure_user(123, "test")
        first = await asyncio.gather(*(self.db.reserve_image_trial(123) for _ in range(5)))
        self.assertEqual(sum(first), 1)
        self.assertTrue(await self.db.image_trial_used())
        retry = await asyncio.gather(*(self.db.reserve_image_trial(123, allow_retry=True) for _ in range(5)))
        self.assertEqual(sum(retry), 1)
        self.assertTrue(await self.db.image_trial_used(allow_retry=True))

    async def _reserved(self, uid):
        return bool(await self.db.reserve_ai_attempt(uid, total_limit=4, personal_limit=2))

    async def test_released_attempt_is_refunded(self):
        await self.db.ensure_user(123, "test")
        ids = [await self.db.reserve_ai_attempt(123, total_limit=4, personal_limit=1)]
        self.assertIsNone(await self.db.reserve_ai_attempt(123, total_limit=4, personal_limit=1))
        await self.db.release_ai_attempt(ids[0])
        self.assertTrue(await self.db.reserve_ai_attempt(123, total_limit=4, personal_limit=1))

    async def test_released_image_trial_can_be_reused(self):
        await self.db.ensure_user(123, "test")
        self.assertTrue(await self.db.reserve_image_trial(123))
        await self.db.release_image_trial(123)
        self.assertFalse(await self.db.image_trial_used())

    async def test_admin_credit_writes_ledger_and_rejects_unknown_user(self):
        await self.db.ensure_user(123, "test")
        self.assertTrue(await self.db.admin_credit(1, 123, 50))
        self.assertFalse(await self.db.admin_credit(1, 999, 50))
        rows = await self.db.ledger(123)
        self.assertEqual(rows[0]["amount"], 50)
        self.assertIn("admin 1", rows[0]["reason"])

    async def test_starter_bonus_is_bonus_credits(self):
        await self.db.ensure_user(123, "test")
        self.assertEqual(await self.db.balances(123), {"paid_credits": 0, "bonus_credits": 50, "balance": 50})

    async def test_spend_bonus_first_then_paid(self):
        await self.db.ensure_user(123, "test")
        await self.db.admin_credit(1, 123, 20)  # -> paid_credits
        self.assertTrue(await self.db.change_balance(123, -60, "x"))
        self.assertEqual(await self.db.balances(123), {"paid_credits": 10, "bonus_credits": 0, "balance": 10})

    async def test_paid_only_ignores_bonus(self):
        await self.db.ensure_user(123, "test")
        self.assertIsNone(await self.db.reserve_credits(123, 7, "claude", paid_only=True))
        await self.db.admin_credit(1, 123, 10)
        res = await self.db.reserve_credits(123, 7, "claude", paid_only=True)
        self.assertEqual((res.paid, res.bonus), (7, 0))
        self.assertEqual((await self.db.balances(123))["bonus_credits"], 50)

    async def test_reserve_capture_returns_rest_and_records_api_usd(self):
        await self.db.ensure_user(123, "test")
        res = await self.db.reserve_credits(123, 7, "m")
        self.assertEqual(await self.db.capture_credits(123, res, 3, "m", api_usd=Decimal("0.001"), model="a/b"), 3)
        self.assertEqual((await self.db.balances(123))["balance"], 47)
        async with self.db.engine.connect() as conn:
            row = (await query(conn, "SELECT amount, api_usd, model FROM ledger WHERE id=:i", i=res.ledger_id)).one()
        self.assertEqual((row[0], row[1], row[2]), (-3, Decimal("0.00100000"), "a/b"))

    async def test_refund_restores_exact_split(self):
        await self.db.ensure_user(123, "test")
        await self.db.admin_credit(1, 123, 10)
        res = await self.db.reserve_credits(123, 55, "m")
        self.assertEqual((res.bonus, res.paid), (50, 5))
        await self.db.refund_credits(123, res, "refund")
        self.assertEqual(await self.db.balances(123), {"paid_credits": 10, "bonus_credits": 50, "balance": 60})
