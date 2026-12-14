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
                ai_attempts, generation_jobs, auth_identities, web_sessions,
                auth_challenges, ledger, wallets, request_claims, saved_prompts, openrouter_price_cache, users RESTART IDENTITY
            """)
            await query(conn, "ALTER SEQUENCE web_account_seq RESTART WITH 5000000000000000")

    async def user(self, uid=123, *, bonus=True, referrer=None):
        """Register a user; claim the (explicit) welcome bonus unless bonus=False."""
        await self.db.ensure_user(uid, "test", referrer)
        if bonus:
            await self.db.claim_welcome_bonus(uid)

    async def expire_bonus(self, uid):
        async with self.db.engine.begin() as conn:
            # simulate an expired promotional bonus: the whole bonus part is the expiring one, and its lifetime is over
            await query(conn, "UPDATE wallets SET bonus_expiring_credits=bonus_credits, bonus_expires_at=now() - interval '1 second' WHERE user_id=:uid", uid=uid)

    async def test_registration_gives_no_credits_and_is_idempotent_under_concurrency(self):
        balances = await asyncio.gather(*(self.db.ensure_user(123, "test") for _ in range(10)))
        self.assertEqual(balances, [0] * 10)
        self.assertEqual(await self.db.ledger(123), [])
        self.assertFalse(await self.db.welcome_bonus_claimed(123))

    async def test_welcome_bonus_is_claimed_once_and_never_expires(self):
        await self.db.ensure_user(123, "test")
        results = await asyncio.gather(*(self.db.claim_welcome_bonus(123) for _ in range(10)))
        self.assertEqual(sum(results), 1)
        self.assertTrue(await self.db.welcome_bonus_claimed(123))
        self.assertEqual(await self.db.balances(123), {"paid_credits": 0, "bonus_credits": 50, "balance": 50})
        self.assertEqual([r["amount"] for r in await self.db.ledger(123)], [50])
        async with self.db.engine.connect() as conn:
            row = (await query(conn, "SELECT bonus_expires_at, bonus_expiring_credits FROM wallets WHERE user_id=123")).one()
        self.assertEqual(tuple(row), (None, 0))  # welcome bonus is permanent
        self.assertIsNone(await self.db.bonus_expiry(123))
        self.assertFalse(await self.db.claim_welcome_bonus(123))
        self.assertFalse(await self.db.claim_welcome_bonus(999))  # unknown telegram_id

    async def test_expired_bonus_is_burned_with_ledger_entry(self):
        await self.user()
        await self.db.admin_credit(1, 123, 20)  # paid
        await self.expire_bonus(123)
        self.assertEqual(await self.db.balances(123), {"paid_credits": 20, "bonus_credits": 0, "balance": 20})
        rows = await self.db.ledger(123)
        self.assertEqual((rows[0]["amount"], "Сгорание" in rows[0]["reason"]), (-50, True))
        self.assertEqual(len(await self.db.ledger(123)), 3)
        await self.db.balances(123)  # burned once only
        self.assertEqual(len(await self.db.ledger(123)), 3)

    async def test_expired_bonus_cannot_be_spent(self):
        await self.user()
        await self.expire_bonus(123)
        self.assertIsNone(await self.db.reserve_credits(123, 2, "m"))
        self.assertEqual((await self.db.balances(123))["balance"], 0)

    async def test_referrer_is_recorded_once_and_never_self_or_overwritten(self):
        await self.user(1, bonus=False)
        await self.user(2, bonus=False)
        await self.db.ensure_user(10, "a", referrer_id=10)   # self-referral
        await self.db.ensure_user(11, "b", referrer_id=1)
        await self.db.ensure_user(11, "b", referrer_id=2)    # overwrite attempt
        await self.db.ensure_user(2, "c", referrer_id=1)     # existing user cannot be re-attributed
        await self.db.ensure_user(12, "d", referrer_id=999)  # unknown referrer
        async with self.db.engine.connect() as conn:
            rows = dict((await query(conn, "SELECT user_id, referrer_id FROM users")).all())
        self.assertEqual((rows[10], rows[11], rows[2], rows[12]), (None, 1, None, None))

    async def test_referral_bonus_only_after_first_payment_once(self):
        await self.user(1, bonus=False)
        await self.user(2, bonus=False, referrer=1)
        self.assertEqual((await self.db.balances(1))["balance"], 0)
        first = await self.db.credit_stars_payment(2, 100, 75, "c1")
        self.assertTrue(first)
        self.assertEqual(first.referrer_id, 1)
        self.assertEqual(await self.db.balances(1), {"paid_credits": 0, "bonus_credits": 20, "balance": 20})
        self.assertEqual(await self.db.balances(2), {"paid_credits": 100, "bonus_credits": 20, "balance": 120})
        again = await self.db.credit_stars_payment(2, 100, 75, "c1")   # redelivered payment
        second = await self.db.credit_stars_payment(2, 100, 75, "c2")  # later payment
        self.assertFalse(again)
        self.assertIsNone(second.referrer_id)
        self.assertEqual((await self.db.balances(1))["bonus_credits"], 20)
        self.assertEqual((await self.db.balances(2))["bonus_credits"], 20)
        async with self.db.engine.connect() as conn:
            expiry = (await query(conn, "SELECT bonus_expires_at > now() + interval '29 days' FROM wallets WHERE user_id=1")).scalar_one()
        self.assertTrue(expiry)

    async def test_payment_without_referrer_gives_no_bonus(self):
        await self.user(2, bonus=False)
        await self.db.credit_stars_payment(2, 100, 75, "c1")
        self.assertEqual((await self.db.balances(2))["bonus_credits"], 0)

    async def test_admin_stats(self):
        await self.user(1)
        await self.db.credit_stars_payment(1, 100, 75, "c1")
        res = await self.db.reserve_credits(1, 5, "m")
        await self.db.capture_credits(1, res, 3, "m", api_usd=Decimal("0.25"), model="a/b")
        stats = await self.db.admin_stats()
        self.assertEqual((stats["users"], stats["stars_all"], stats["sold_all"], stats["stars_24h"]), (1, 75, 100, 75))
        self.assertEqual(stats["api_usd_all"], Decimal("0.25"))
        self.assertEqual((stats["bonus_credits"], stats["bonus_holders"]), (47, 1))
        await self.expire_bonus(1)
        self.assertEqual((await self.db.admin_stats())["bonus_credits"], 0)

    async def test_concurrent_debits_never_overdraw(self):
        await self.user()
        results = await asyncio.gather(*(self.db.change_balance(123, -20, "test") for _ in range(10)))
        self.assertEqual(sum(results), 2)
        self.assertEqual(await self.db.ensure_user(123, "test"), 10)
        self.assertEqual(sum(r["amount"] for r in await self.db.ledger(123)), 10)

    async def test_balance_and_ledger_rollback_together(self):
        await self.user()
        with self.assertRaises(IntegrityError):
            await self.db.change_balance(123, -10, None)
        self.assertEqual(await self.db.ensure_user(123, "test"), 50)
        self.assertEqual(len(await self.db.ledger(123)), 1)

    async def test_model_switch_requires_new_consent(self):
        await self.user()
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

    async def test_every_catalog_text_model_can_be_selected(self):
        """Regression: the preferences_model_slot_check constraint must accept every Sprint 5 slot (migration 0006)."""
        import models_catalog as mc
        await self.user()
        current = "primary"
        for key in mc.TEXT_BY_KEY:
            changed = await self.db.select_model(123, key)
            self.assertEqual(changed, key != current, key)
            self.assertEqual(await self.db.model_slot(123), key)
            current = key
        with self.assertRaises(ValueError):
            await self.db.select_model(123, "nope")

    async def test_request_claim_is_once_per_user_and_expires_only_after_retention(self):
        import asyncio
        from database import CLAIM_RETENTION_HOURS
        await self.user(123)
        await self.user(124)
        self.assertTrue(await self.db.claim_request(123, "rid-12345678"))
        self.assertFalse(await self.db.claim_request(123, "rid-12345678"))
        self.assertTrue(await self.db.claim_request(124, "rid-12345678"))  # ids are per user
        results = await asyncio.gather(*(self.db.claim_request(123, "rid-parallel1") for _ in range(8)))
        self.assertEqual(sum(results), 1)
        async with self.db.engine.begin() as conn:
            await query(conn, "UPDATE request_claims SET created_at=now() - make_interval(hours => :h) WHERE request_id='rid-12345678' AND user_id=123",
                        h=CLAIM_RETENTION_HOURS - 1)
        self.assertFalse(await self.db.claim_request(123, "rid-12345678"))  # still inside the retention window
        async with self.db.engine.begin() as conn:
            await query(conn, "UPDATE request_claims SET created_at=now() - make_interval(hours => :h) WHERE request_id='rid-12345678' AND user_id=123",
                        h=CLAIM_RETENTION_HOURS + 1)
        self.assertTrue(await self.db.claim_request(123, "rid-12345678"))  # purged

    async def test_capture_records_whether_cost_is_estimated(self):
        await self.user()
        first = await self.db.reserve_credits(123, 5, "m")
        await self.db.capture_credits(123, first, 3, "m", api_usd=Decimal("0.01"), model="a/b", api_estimated=True)
        second = await self.db.reserve_credits(123, 5, "m")
        await self.db.capture_credits(123, second, 3, "m", api_usd=Decimal("0.02"), model="a/b")
        async with self.db.engine.connect() as conn:
            flags = [r[0] for r in (await query(conn, "SELECT api_usd_estimated FROM ledger WHERE id IN (:a,:b) ORDER BY id",
                                                a=first.ledger_id, b=second.ledger_id)).all()]
        self.assertEqual(flags, [True, False])
        stats = await self.db.admin_stats()
        self.assertEqual(stats["api_usd_est_all"], Decimal("0.01"))
        self.assertEqual(stats["api_usd_all"], Decimal("0.03"))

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

    async def test_web_chat_dialog_queries_respect_ownership(self):
        for uid in (123, 456):
            await self.db.ensure_user(uid, "test")
        await self.db.save_exchange(123, "первый вопрос", "ответ", kind="ai")
        first = (await self.db.list_dialogs(123))[1]
        second = await self.db.fresh_dialog(123)
        self.assertNotEqual(first, second)
        self.assertEqual(await self.db.fresh_dialog(123), second)  # an empty current dialog is reused
        await self.db.save_exchange(456, "чужой", "секрет", kind="ai")
        rows, current = await self.db.list_dialogs(123)
        self.assertEqual((current, [(r["id"], r["first_prompt"], r["total"]) for r in rows]), (second, [(first, "первый вопрос", 2)]))
        self.assertEqual([m["content"] for m in await self.db.dialog_messages(123, first)], ["первый вопрос", "ответ"])
        foreign = (await self.db.list_dialogs(456))[1]
        self.assertIsNone(await self.db.dialog_messages(123, foreign))
        self.assertFalse(await self.db.activate_dialog(123, foreign))
        self.assertTrue(await self.db.activate_dialog(123, first))
        self.assertEqual((await self.db.list_dialogs(123))[1], first)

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
        await self.user()
        self.assertEqual(await self.db.balances(123), {"paid_credits": 0, "bonus_credits": 50, "balance": 50})

    async def test_spend_bonus_first_then_paid(self):
        await self.user()
        await self.db.admin_credit(1, 123, 20)  # -> paid_credits
        self.assertTrue(await self.db.change_balance(123, -60, "x"))
        self.assertEqual(await self.db.balances(123), {"paid_credits": 10, "bonus_credits": 0, "balance": 10})

    async def test_paid_only_ignores_bonus(self):
        await self.user()
        self.assertIsNone(await self.db.reserve_credits(123, 7, "claude", paid_only=True))
        await self.db.admin_credit(1, 123, 10)
        res = await self.db.reserve_credits(123, 7, "claude", paid_only=True)
        self.assertEqual((res.paid, res.bonus), (7, 0))
        self.assertEqual((await self.db.balances(123))["bonus_credits"], 50)

    async def test_reserve_capture_returns_rest_and_records_api_usd(self):
        await self.user()
        res = await self.db.reserve_credits(123, 7, "m")
        self.assertEqual(await self.db.capture_credits(123, res, 3, "m", api_usd=Decimal("0.001"), model="a/b"), 3)
        self.assertEqual((await self.db.balances(123))["balance"], 47)
        async with self.db.engine.connect() as conn:
            row = (await query(conn, "SELECT amount, api_usd, model FROM ledger WHERE id=:i", i=res.ledger_id)).one()
        self.assertEqual((row[0], row[1], row[2]), (-3, Decimal("0.00100000"), "a/b"))

    async def test_refund_restores_exact_split(self):
        await self.user()
        await self.db.admin_credit(1, 123, 10)
        res = await self.db.reserve_credits(123, 55, "m")
        self.assertEqual((res.bonus, res.paid), (50, 5))
        await self.db.refund_credits(123, res, "refund")
        self.assertEqual(await self.db.balances(123), {"paid_credits": 10, "bonus_credits": 50, "balance": 60})
