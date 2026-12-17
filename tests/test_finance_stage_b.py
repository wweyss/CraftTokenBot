"""Finance audit stage B (mocked providers, in-memory DB): durable photo subjobs, global API semaphore, idempotent prompt
enhancer, frozen Stars invoice terms, refunded payments, admin diagnostics, privacy of the operations history."""
import asyncio
import os
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock, MagicMock

import admin_tools
import fal_client
import main
import payments
import web_jobs
import web_platform
from ai_provider import AIError
from spool import Spooled
from test_batch_long_video import ScriptedBackend
from test_prompt_enhance import BillingDB, EnhanceCase
from test_sprint6_jobs import PNG, JobCase


class SubjobTests(JobCase):
    def row(self):
        return next(iter(self.db.by_id.values()))

    async def test_restart_mid_batch_keeps_finished_images_and_never_resends_a_started_one(self):
        self.jobs.backend = self.backend = ScriptedBackend()
        self.assertEqual((await self.post(self.form(count="4"))).status, 202)
        await self.settle()
        row = self.row()
        # rebuild the state of a crash: image 0 stored, image 1 was in flight, 2 and 3 never started
        key = row["result"]["files"][0]["key"]
        sub = self.db.sub[str(row["id"])]
        sub[0].update(status="done", storage_key=key, mime="image/png", filename="x.png", api_usd=Decimal("0.04"))
        sub[1].update(status="started")
        sub[2].update(status="pending")
        sub[3].update(status="pending")
        self.db.wallet["paid"] = 72 + 0
        row.update(status="running", charged_credits=None, result=None)
        self.backend.calls = 0
        jobs = web_jobs.WebJobs(self.db, self.storage, self.backend)
        await jobs.recover({**row})
        self.assertEqual(jobs.heavy_queue.qsize(), 1)       # resumed, not sent to reconciliation / refunded
        self.jobs.queue, self.jobs.heavy_queue = jobs.queue, jobs.heavy_queue
        self.workers.append(asyncio.create_task(jobs._worker(heavy=True)))
        await jobs.heavy_queue.join()
        row = self.row()
        self.assertEqual(self.backend.calls, 2)              # only the two untouched images were generated
        self.assertEqual({r["status"] for r in self.db.sub[str(row["id"])].values()}, {"done", "lost"})
        self.assertEqual((row["status"], row["charged_credits"], len(row["result"]["files"])), ("succeeded", 21, 3))  # lost one not charged

    async def test_timeout_of_the_slow_images_keeps_and_charges_the_finished_ones(self):
        gate = asyncio.Event()

        class Slow(ScriptedBackend):
            async def image(self, *a):
                self.calls += 1
                if self.calls > 2:
                    await gate.wait()
                return SimpleNamespace(data=PNG, filename="x.png", api_usd=None)
        self.jobs.backend = self.backend = Slow()
        with mock.patch.object(web_jobs, "BATCH_TIMEOUT", 0.3):
            self.assertEqual((await self.post(self.form(count="4"))).status, 202)
            await self.settle()
        row = self.row()
        self.assertEqual((row["status"], row["charged_credits"], len(row["result"]["files"])), ("succeeded", 14, 2))
        self.assertEqual(self.db.wallet["paid"], 100 - 14)   # the other 14 reserved credits came back

    async def test_provider_calls_are_limited_by_a_global_semaphore(self):
        state = {"now": 0, "peak": 0}

        class Counting(ScriptedBackend):
            async def image(self, *a):
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
                await asyncio.sleep(0.05)
                state["now"] -= 1
                return SimpleNamespace(data=PNG, filename="x.png", api_usd=None)
        self.jobs.backend = Counting()
        self.jobs._api_slots = asyncio.Semaphore(2)
        self.assertEqual((await self.post(self.form(count="4"))).status, 202)
        await self.settle()
        self.assertEqual(state["peak"], 2)
        self.assertEqual(self.row()["charged_credits"], 28)

    async def test_every_image_cost_and_request_id_is_stored(self):
        class Rid(ScriptedBackend):
            async def image(self, *a):
                self.calls += 1
                return SimpleNamespace(data=PNG, filename="x.png", api_usd=Decimal("0.03"), request_id=f"r{self.calls}")
        self.jobs.backend = Rid()
        self.assertEqual((await self.post(self.form(count="2"))).status, 202)
        await self.settle()
        rows = list(self.db.sub[str(self.row()["id"])].values())
        self.assertEqual(sorted(r["provider_request_id"] for r in rows), ["r1", "r2"])
        self.assertTrue(all(r["api_usd"] == Decimal("0.03") and not r["usd_estimated"] for r in rows))


class EnhanceDB(BillingDB):
    def __init__(self):
        super().__init__()
        self.requests = {}

    async def enhance_claim(self, uid, rid, fp):
        old = self.requests.get((uid, rid))
        if old is None:
            self.requests[(uid, rid)] = {"fingerprint": fp, "state": "pending", "result_text": None, "credits": None}
            return "new", None
        return ("conflict" if old["fingerprint"] != fp else old["state"]), old

    async def enhance_finish(self, uid, rid, state, text=None, credits=None):
        self.requests[(uid, rid)].update(state=state, result_text=text, credits=credits)


class EnhanceIdempotencyTests(EnhanceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = EnhanceDB
        self.db.requests = {}

    BODY = {"prompt": "кот на крыше", "mode": "fast", "kind": "image", "request_id": "abcdef123456"}

    async def test_retry_after_a_network_failure_never_pays_twice(self):
        await self.login()
        first = await self.post(self.BODY)
        self.assertEqual(first.status, 200)
        retry = await self.post(self.BODY)
        again = await retry.json()
        self.assertEqual((retry.status, again["ok"], again.get("replayed")), (200, True, True))
        self.assertEqual([c[0] for c in self.db.calls].count("reserve"), 1)  # one reservation, one capture, one provider call
        self.assertEqual(len(self.seen), 1)
        self.assertEqual(self.db.balance, 4)

    async def test_same_request_id_with_other_text_is_a_conflict(self):
        await self.login()
        await self.post(self.BODY)
        r = await self.post({**self.BODY, "prompt": "собака"})
        self.assertEqual(r.status, 409)
        self.assertEqual(self.db.balance, 4)

    async def test_failed_attempt_is_not_charged_and_is_reported_as_refunded(self):
        await self.login()
        async def broken(mode, kind, prompt):
            raise AIError("down")
        self.platform.enhancer = broken
        self.assertEqual((await self.post(self.BODY)).status, 502)
        self.assertEqual(self.db.balance, 5)
        retry = await self.post(self.BODY)
        self.assertEqual(retry.status, 502)
        self.assertEqual([c[0] for c in self.db.calls].count("reserve"), 1)  # the retry did not even try to charge


class PaymentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main.db = MagicMock()
        main.db.ensure_user = AsyncMock(return_value=0)
        main.db.balances = AsyncMock(return_value={"paid_credits": 100, "bonus_credits": 0, "balance": 100})
        main.profiles.clear()

    def pay(self, payload, amount=75, currency="XTR", charge="c1"):
        return SimpleNamespace(invoice_payload=payload, currency=currency, total_amount=amount, telegram_payment_charge_id=charge)

    def msg(self, **kw):
        return SimpleNamespace(from_user=SimpleNamespace(id=7, username=None, full_name="x"), answer=AsyncMock(), bot=SimpleNamespace(send_message=AsyncMock()), **kw)

    async def test_credits_come_from_the_frozen_intent_not_from_the_current_tariff(self):
        iid = "22222222-2222-4222-8222-222222222222"
        # the invoice was issued when 100 credits cost 60 stars; the tariff has changed since
        main.db.payment_intent = AsyncMock(return_value={"id": iid, "user_id": 7, "provider": "telegram_stars", "credits": 100,
                                                          "amount_minor": 60, "currency": "XTR", "status": "pending"})
        main.db.credit_stars_payment = AsyncMock(return_value=True)
        m = self.msg(successful_payment=self.pay(f"pi:{iid}", amount=60))
        await main.successful_payment(m)
        main.db.credit_stars_payment.assert_awaited_once_with(7, 100, 60, "c1", intent_id=iid)

    async def test_wrong_amount_wrong_user_and_wrong_currency_are_not_credited(self):
        iid = "22222222-2222-4222-8222-222222222222"
        main.db.payment_intent = AsyncMock(return_value={"id": iid, "user_id": 7, "provider": "telegram_stars", "credits": 100,
                                                          "amount_minor": 75, "currency": "XTR", "status": "pending"})
        main.db.credit_stars_payment = AsyncMock()
        for pay in (self.pay(f"pi:{iid}", amount=1), self.pay(f"pi:{iid}", currency="USD"), self.pay("pi:not-a-uuid")):
            await main.successful_payment(self.msg(successful_payment=pay))
        main.db.credit_stars_payment.assert_not_awaited()
        other = self.msg(successful_payment=self.pay(f"pi:{iid}"))
        other.from_user.id = 8
        await main.successful_payment(other)
        main.db.credit_stars_payment.assert_not_awaited()

    async def test_double_successful_payment_event_credits_once_and_stays_silent(self):
        iid = "22222222-2222-4222-8222-222222222222"
        main.db.payment_intent = AsyncMock(return_value={"id": iid, "user_id": 7, "provider": "telegram_stars", "credits": 100,
                                                          "amount_minor": 75, "currency": "XTR", "status": "paid"})
        main.db.credit_stars_payment = AsyncMock(return_value=False)  # the ledger charge_id guard says: already credited
        m = self.msg(successful_payment=self.pay(f"pi:{iid}"))
        await main.successful_payment(m)
        m.answer.assert_not_awaited()

    async def test_refunded_payment_debits_once_and_tells_the_user(self):
        main.db.refund_stars_payment = AsyncMock(return_value={"done": True, "debited": 100, "deficit": 0})
        m = self.msg(refunded_payment=SimpleNamespace(currency="XTR", telegram_payment_charge_id="c1"))
        await main.refunded_payment(m)
        main.db.refund_stars_payment.assert_awaited_once_with(7, "c1")
        self.assertIn("Платёж возвращён", m.answer.await_args.args[0])

    def test_intent_payload_round_trip(self):
        iid = "33333333-3333-4333-8333-333333333333"
        self.assertEqual(payments.intent_id_from_payload(payments.intent_payload(iid)), iid)
        self.assertIsNone(payments.intent_id_from_payload("topup:p1000:7"))


class PrivacyTests(unittest.TestCase):
    def test_history_rows_hide_admin_and_foreign_ids_and_show_state(self):
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)
        row = web_platform.public_operation({"amount": 100, "reason": "Начисление администратора (admin 5551234)", "created_at": now})
        self.assertNotIn("5551234", str(row))
        row = web_platform.public_operation({"amount": 20, "reason": "Бонус за приглашённого друга (ID 99887766)", "created_at": now})
        self.assertNotIn("99887766", str(row))
        row = web_platform.public_operation({"amount": -14, "reason": "Резерв: Фото ×4", "created_at": now, "state": "reserved", "partial": True, "reconciling": False})
        self.assertEqual((row["state"], row["partial"], row["reason"]), ("reserved", True, "Фото ×4"))


class AdminToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_view_is_journaled_before_it_is_shown(self):
        db = MagicMock()
        order = []
        db.audit = AsyncMock(side_effect=lambda *a, **k: order.append("audit"))
        db.admin_open_reservations = AsyncMock(side_effect=lambda *a, **k: order.append("read") or [])
        text = await admin_tools.run_view(db, 5, "reservations")
        self.assertEqual(order, ["audit", "read"])
        self.assertIn("Пусто", text)
        self.assertIn("/diag", await admin_tools.run_view(db, 5, "nonsense"))

    async def test_resolve_validates_input_and_journals_in_the_database_layer(self):
        db = MagicMock()
        db.resolve_reconciliation = AsyncMock(return_value="refunded")
        self.assertIn("UUID", await admin_tools.run_resolve(db, 5, "not-a-uuid refund"))
        db.resolve_reconciliation.assert_not_awaited()
        job = "44444444-4444-4444-8444-444444444444"
        self.assertIn("возвращены", await admin_tools.run_resolve(db, 5, f"{job} refund спор"))
        db.resolve_reconciliation.assert_awaited_once_with(5, job, "refund", "спор")

    async def test_commands_are_closed_to_non_admins(self):
        msg = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock())
        with mock.patch.dict(os.environ, {"ADMIN_IDS": "5"}):
            main.db = MagicMock()
            await main.admin_diag(msg, SimpleNamespace(args="jobs"))
            await main.admin_resolve(msg, SimpleNamespace(args="x refund"))
        self.assertEqual(msg.answer.await_count, 2)
        main.db.audit.assert_not_called()


class StreamingDownloadTests(unittest.IsolatedAsyncioTestCase):
    class Resp:
        def __init__(self, chunks, status=200):
            self.status, self.chunks = status, chunks
            self.content = self

        async def iter_chunked(self, n):
            for c in self.chunks:
                yield c

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    def session(self, chunks, status=200):
        return SimpleNamespace(get=lambda *a, **k: self.Resp(chunks, status))

    async def test_download_streams_to_a_temp_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"FAL_SPOOL_DIR": d}):
            got = await fal_client._download(self.session([b"abc", b"def"]), "https://cdn.example.com/y.mp4", "видео", to_disk=True)
            self.assertIsInstance(got, Spooled)
            self.assertEqual((got.size, got.read()), (6, b"abcdef"))
            got.cleanup()
            self.assertEqual(os.listdir(d), [])

    async def test_oversized_failed_or_empty_download_leaves_nothing_on_disk(self):
        import tempfile
        from ai_provider import AIError
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"FAL_SPOOL_DIR": d}), mock.patch.object(fal_client, "MAX_FILE", 4):
            for chunks, status in (([b"abc", b"de"], 200), ([], 200), ([b"a"], 500)):
                with self.assertRaises(AIError):
                    await fal_client._download(self.session(chunks, status), "https://cdn.example.com/y.mp4", "видео", to_disk=True)
            self.assertEqual(os.listdir(d), [])

    async def test_a_full_disk_refuses_before_downloading(self):
        import tempfile
        from ai_provider import AIError
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"FAL_SPOOL_DIR": d}), \
                mock.patch.object(fal_client.shutil, "disk_usage", lambda p: SimpleNamespace(free=1)):
            with self.assertRaises(AIError):
                await fal_client._download(self.session([b"abc"]), "https://cdn.example.com/y.mp4", "видео", to_disk=True)
            self.assertEqual(os.listdir(d), [])

    async def test_spooled_file_is_moved_into_storage_without_a_copy_through_ram(self):
        import tempfile
        import web_storage
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as spool:
            path = os.path.join(spool, "fal-1.part")
            with open(path, "wb") as handle:
                handle.write(b"\x00\x00\x00\x18ftypmp42" + b"v" * 50)
            storage = web_storage.ResultStorage(d, 1)
            key = storage.adopt(Spooled(path, 62), "video/mp4")
            self.assertFalse(os.path.exists(path))
            self.assertTrue(os.path.isfile(storage.path(key)))


class CeilingTests(unittest.TestCase):
    def test_text_quote_has_a_ceiling_not_below_the_start_price(self):
        import models_catalog as mc
        from cbr_rate import get_usd_rub  # noqa: F401
        spec = next(s for s in mc.CATALOG if s.kind == "text")
        q = asyncio.run(mc.quote(spec, catalog={}, cbr=Decimal("90"), media={}))
        self.assertIsNotNone(q.ceiling)
        self.assertGreaterEqual(q.ceiling, q.credits)


if __name__ == "__main__":
    unittest.main()


class UbarStaticTests(unittest.TestCase):
    def test_no_script_hides_the_composer_bar(self):
        import re
        html = open(os.path.join(os.path.dirname(__file__), "..", "app.html"), encoding="utf-8").read()
        script = html[html.index("<script", html.index("</style>")):]
        self.assertFalse(re.search(r"ucomp-bar[^;\n]{0,80}(style\.display|\.hidden\s*=|classList\.add\('(hidden|is-hidden)'\))", script))
        self.assertFalse(re.search(r"upills[^;\n]{0,80}(style\.display|\.hidden\s*=)", script))
