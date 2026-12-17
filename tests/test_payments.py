import os
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy.engine import make_url

import main
from database import Database, query
from payments import PACKAGES, invoice_kwargs, package_from_payload, payment_valid

EXPECTED = [(1000, 85), (2600, 210), (5300, 420), (11000, 840), (28500, 2090)]  # 10 credits = 1 RUB; 100/250/500/1000/2500 RUB


def payment(key="p1000", uid=7, currency="XTR", amount=None, charge="ch1"):
    pkg = PACKAGES[key]
    return SimpleNamespace(invoice_payload=f"topup:{key}:{uid}", currency=currency,
                           total_amount=pkg.stars if amount is None else amount, telegram_payment_charge_id=charge)


class InvoiceTests(unittest.TestCase):
    def test_package_table(self):
        self.assertEqual([(p.credits, p.stars) for p in PACKAGES.values()], EXPECTED)

    def test_invoice_is_stars(self):
        kw = invoice_kwargs(7, PACKAGES["p2600"])
        self.assertEqual(kw["currency"], "XTR")
        self.assertEqual(kw["provider_token"], "")
        self.assertEqual([(p.amount) for p in kw["prices"]], [210])
        self.assertEqual(kw["payload"], "topup:p2600:7")

    def test_payload_bound_to_user_and_package(self):
        self.assertIs(package_from_payload("topup:p1000:7", 7), PACKAGES["p1000"])
        for bad in ("topup:p1000:8", "topup:p999:7", "x:p1000:7", "garbage", None):
            self.assertIsNone(package_from_payload(bad, 7))

    def test_payment_validation(self):
        self.assertIs(payment_valid(payment(), 7), PACKAGES["p1000"])
        self.assertIsNone(payment_valid(payment(currency="USD"), 7))
        self.assertIsNone(payment_valid(payment(amount=1), 7))
        self.assertIsNone(payment_valid(payment(), 8))


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main.db = MagicMock()
        main.db.ensure_user = AsyncMock(return_value=0)
        main.db.balances = AsyncMock(return_value={"paid_credits": 100, "bonus_credits": 50, "balance": 150})
        main.db.create_payment_intent = AsyncMock(return_value={"id": "11111111-1111-4111-8111-111111111111"})
        main.profiles.clear()

    def message(self, pay):
        return SimpleNamespace(from_user=SimpleNamespace(id=7, username=None, full_name="x"), successful_payment=pay, answer=AsyncMock())

    async def test_success_credits_paid_and_sends_receipt(self):
        main.db.credit_stars_payment = AsyncMock(return_value=True)
        msg = self.message(payment())
        await main.successful_payment(msg)
        main.db.credit_stars_payment.assert_awaited_once_with(7, 1000, 85, "ch1", intent_id=None)
        self.assertIn("Зачислено на основной баланс", msg.answer.await_args.args[0])

    async def test_duplicate_is_silent(self):
        main.db.credit_stars_payment = AsyncMock(return_value=False)
        msg = self.message(payment())
        await main.successful_payment(msg)
        msg.answer.assert_not_awaited()

    async def test_tampered_amount_not_credited(self):
        main.db.credit_stars_payment = AsyncMock()
        msg = self.message(payment(amount=1))
        await main.successful_payment(msg)
        main.db.credit_stars_payment.assert_not_awaited()

    async def test_pre_checkout(self):
        ok = SimpleNamespace(from_user=SimpleNamespace(id=7), answer=AsyncMock(), **{k: v for k, v in vars(payment()).items() if k != "telegram_payment_charge_id"})
        await main.pre_checkout(ok)
        ok.answer.assert_awaited_once_with(ok=True)
        bad = SimpleNamespace(from_user=SimpleNamespace(id=8), answer=AsyncMock(), invoice_payload="topup:p1000:7", currency="XTR", total_amount=85)
        await main.pre_checkout(bad)
        self.assertFalse(bad.answer.await_args.kwargs["ok"])

    async def test_profile_split_and_refresh(self):
        user = SimpleNamespace(id=7, username="test", full_name="Test")
        self.assertEqual(await main.register(user), 150)
        self.assertEqual(main.profiles[7]["paid_credits"], 100)
        self.assertEqual(main.profiles[7]["bonus_credits"], 50)
        self.assertEqual(main.profiles[7]["balance"], 150)
        self.assertEqual(len(main.profiles[7]["packages"]), 5)
        main.db.balances.return_value = {"paid_credits": 400, "bonus_credits": 50, "balance": 450}
        await main.refresh_balance(7)
        self.assertEqual((main.profiles[7]["paid_credits"], main.profiles[7]["bonus_credits"], main.profiles[7]["balance"]), (400, 50, 450))

    async def test_mini_app_topup_invoice_only_after_authentication(self):
        from test_mini_app import signed, TOKEN
        msg = self.message(None)
        msg.answer_invoice = AsyncMock()
        msg.web_app_data = SimpleNamespace(data=json.dumps({"action": "topup", "package": "p5300", "init_data": signed()}))
        with patch.dict(os.environ, {"BOT_TOKEN": TOKEN}):
            await main.mini_app_data(msg)
            kw = msg.answer_invoice.await_args.kwargs
            self.assertEqual((kw["currency"], kw["prices"][0].amount, kw["payload"]), ("XTR", 420, "pi:11111111-1111-4111-8111-111111111111"))
            msg.answer_invoice.reset_mock()
            msg.web_app_data.data = json.dumps({"action": "topup", "package": "p5300", "init_data": signed(user_id=8)})
            await main.mini_app_data(msg)
            msg.answer_invoice.assert_not_awaited()

    async def test_keyboard_topup_with_empty_init_data(self):
        from mini_app import build_profile_url
        from urllib.parse import parse_qs, urlsplit
        from test_mini_app import TOKEN
        q = parse_qs(urlsplit(build_profile_url("https://example.com/app", {"id": 7}, TOKEN)).query)
        payload = {"action": "topup", "package": "p1000", "init_data": "",
                   "profile_data": q["data"][0], "profile_sig": q["sig"][0]}
        msg = self.message(None)
        msg.answer_invoice = AsyncMock()
        msg.web_app_data = SimpleNamespace(data=json.dumps(payload))
        with patch.dict(os.environ, {"BOT_TOKEN": TOKEN}):
            await main.mini_app_data(msg)
            self.assertEqual(msg.answer_invoice.await_args.kwargs["prices"][0].amount, 85)
            msg.answer_invoice.reset_mock()
            msg.from_user.id = 8
            await main.mini_app_data(msg)
            msg.answer_invoice.assert_not_awaited()

    async def test_buy_sends_invoice(self):
        cb = SimpleNamespace(data="topup:buy:p5300", from_user=SimpleNamespace(id=7, username=None, full_name="x"),
                             answer=AsyncMock(), message=SimpleNamespace(answer_invoice=AsyncMock()))
        await main.topup_buy(cb)
        kw = cb.message.answer_invoice.await_args.kwargs
        self.assertEqual((kw["currency"], kw["prices"][0].amount), ("XTR", 420))


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs disposable PostgreSQL (TEST_DATABASE_URL)")
class StarsLedgerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = os.environ["TEST_DATABASE_URL"]
        parsed = make_url(url)
        if parsed.database != "gptstudio_test" or parsed.username != "gptstudio_ci":
            self.fail("Refusing to reset a non-test database")
        self.db = Database(url)
        self.addAsyncCleanup(self.db.close)
        await self.db.init()
        async with self.db.engine.begin() as conn:
            await query(conn, "TRUNCATE messages, preferences, dialogs, image_retry, image_trial, ai_attempts, request_claims, generation_jobs, generation_subjobs, payment_intents, enhance_requests, admin_audit_log, auth_identities, web_sessions, auth_challenges, ledger, wallets, saved_prompts, openrouter_price_cache, users RESTART IDENTITY")
            await query(conn, "ALTER SEQUENCE web_account_seq RESTART WITH 5000000000000000")
        await self.db.ensure_user(7, "t")
        await self.db.claim_welcome_bonus(7)

    async def test_credits_paid_once_per_charge_id(self):
        self.assertTrue(await self.db.credit_stars_payment(7, 100, 75, "ch1"))
        self.assertFalse(await self.db.credit_stars_payment(7, 100, 75, "ch1"))
        self.assertEqual(await self.db.balances(7), {"paid_credits": 100, "bonus_credits": 50, "balance": 150})
        rows = [r for r in await self.db.ledger(7) if "ch1" in r["reason"]]
        self.assertEqual(len(rows), 1)
        self.assertTrue(await self.db.credit_stars_payment(7, 300, 199, "ch2"))

    async def test_concurrent_duplicate_credits_once(self):
        import asyncio
        res = await asyncio.gather(*(self.db.credit_stars_payment(7, 100, 75, "same") for _ in range(8)))
        self.assertEqual(sum(bool(r) for r in res), 1)
        self.assertEqual(sum(res), 1)
        self.assertEqual((await self.db.balances(7))["paid_credits"], 100)


if __name__ == "__main__":
    unittest.main()
