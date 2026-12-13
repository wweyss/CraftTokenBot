"""POST /api/prompts/enhance (auth, CSRF, moderation, 1-credit billing, fast/creative), history kind filter, migration 0013."""
import re
import unittest
from unittest import mock

import database
from test_sprint6 import ORIGIN, FakeDB, PlatformCase, ROOT


class Res:
    def __init__(self, total):
        self.total = total


class BillingDB(FakeDB):
    def __init__(self):
        super().__init__()
        self.balance, self.calls, self.kinds = 5, [], []

    async def reserve_credits(self, uid, amount, reason, *, paid_only=False):
        self.calls.append(("reserve", amount))
        if self.balance < amount:
            return None
        self.balance -= amount
        return Res(amount)

    async def capture_credits(self, uid, reservation, final, reason, **kw):
        self.calls.append(("capture", final, kw.get("model")))
        return final

    async def refund_credits(self, uid, reservation, reason):
        self.balance += reservation.total
        self.calls.append(("refund", reservation.total))

    async def list_generations(self, uid, limit=20, cursor=None, kind=None):
        self.kinds.append(kind)
        return [], False


class EnhanceCase(PlatformCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = BillingDB
        self.db.balance, self.db.calls, self.db.kinds = 5, [], []
        self.seen = []

        async def enhancer(mode, kind, prompt):
            self.seen.append((mode, kind, prompt))
            return f"Улучшено[{mode}/{kind}]: {prompt}", "0.0004", False, "deepseek/deepseek-chat"
        self.platform.enhancer = enhancer

    async def post(self, body, *, csrf=True, origin=True):
        headers = dict(ORIGIN) if origin else {}
        if csrf:
            headers["X-CSRF-Token"] = await self.csrf()
        return await self.client.post("/api/prompts/enhance", json=body, headers=headers)

    GOOD = {"prompt": "кот на крыше", "mode": "fast", "kind": "image"}

    async def test_requires_login(self):
        r = await self.client.post("/api/prompts/enhance", json=self.GOOD, headers=ORIGIN)
        self.assertEqual(r.status, 401)
        self.assertEqual(self.db.calls, [])

    async def test_requires_csrf_and_origin(self):
        await self.login()
        self.assertEqual((await self.post(self.GOOD, csrf=False)).status, 403)
        self.assertEqual((await self.post(self.GOOD, origin=False)).status, 403)
        self.assertEqual(self.db.calls, [])
        self.assertEqual(self.seen, [])

    async def test_moderation_blocks_before_any_charge(self):
        await self.login()
        with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=False)):
            r = await self.post(self.GOOD)
        self.assertEqual(r.status, 422)
        self.assertEqual((self.db.calls, self.seen), ([], []))

    async def test_fast_and_creative_charge_one_credit(self):
        await self.login()
        for mode, kind in (("fast", "image"), ("creative", "video")):
            with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
                r = await self.post({"prompt": "кот", "mode": mode, "kind": kind})
            body = await r.json()
            self.assertEqual((r.status, body["ok"], body["credits"]), (200, True, 1))
            self.assertIn(f"{mode}/{kind}", body["prompt"])
        self.assertEqual([c[:2] for c in self.db.calls], [("reserve", 1), ("capture", 1)] * 2)
        self.assertEqual(self.db.balance, 3)
        self.assertEqual([s[:2] for s in self.seen], [("fast", "image"), ("creative", "video")])

    async def test_invalid_input_rejected_without_charge(self):
        await self.login()
        for bad in ({"prompt": "", "mode": "fast", "kind": "image"}, {"prompt": "x" * 1001, "mode": "fast", "kind": "image"},
                    {"prompt": "x", "mode": "turbo", "kind": "image"}, {"prompt": "x", "mode": "fast", "kind": "chat"},
                    {"prompt": 5, "mode": "fast", "kind": "image"}, [1]):
            self.assertEqual((await self.post(bad)).status, 400)
        self.assertEqual(self.db.calls, [])

    async def test_insufficient_funds(self):
        await self.login()
        self.db.balance = 0
        with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
            r = await self.post(self.GOOD)
        self.assertEqual(r.status, 402)
        self.assertEqual(self.seen, [])

    async def test_provider_failure_refunds(self):
        await self.login()

        async def boom(mode, kind, prompt):
            raise RuntimeError("provider down: secret-detail")
        self.platform.enhancer = boom
        with mock.patch("moderation.is_allowed", mock.AsyncMock(return_value=True)):
            r = await self.post(self.GOOD)
        body = await r.json()
        self.assertEqual(r.status, 502)
        self.assertNotIn("secret", str(body))
        self.assertEqual(self.db.balance, 5)
        self.assertEqual([c[0] for c in self.db.calls], ["reserve", "refund"])


class HistoryKind(PlatformCase):
    async def test_kind_filter_is_validated_and_passed(self):
        self.db.__class__ = BillingDB
        self.db.balance, self.db.calls, self.db.kinds = 0, [], []
        await self.login()
        self.assertEqual((await self.client.get("/api/miniapp/history?kind=image")).status, 200)
        self.assertEqual((await self.client.get("/api/miniapp/history?kind=bogus")).status, 400)
        self.assertEqual(self.db.kinds, ["image"])


class Migration0013(unittest.TestCase):
    def test_grants_are_minimal_and_guarded(self):
        text = (ROOT / "migrations/versions/0013_grant_hidden_at_privileges.py").read_text(encoding="utf-8")
        self.assertIn('down_revision = "0012_history_retention"', text)
        self.assertIn("IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app')", text)
        self.assertIn("GRANT SELECT, INSERT, UPDATE ON dialogs TO gptstudio_app;", text)
        self.assertIn("GRANT UPDATE (hidden_at) ON generation_jobs TO gptstudio_app;", text)
        self.assertNotRegex(text, r"(?i)\bDELETE\b|\bTRUNCATE\b|DROP\s|ALL PRIVILEGES")
        self.assertEqual(re.search(r'^revision = "([^"]+)"', text, re.M).group(1), "0013_grant_hidden_at_privileges")


if __name__ == "__main__":
    unittest.main()
