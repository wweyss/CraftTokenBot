"""RUB (YooKassa) and crypto checkout: consent, frozen intent with the legal edition, authoritative status re-read, idempotent crediting."""
import hashlib
import hmac
import json
import unittest
from unittest import mock

import payment_gateways as pg
from database import PaymentMismatch
from test_sprint6 import ORIGIN, FakeDB, PlatformCase

LEGAL = {"LEGAL_APPROVED": "1", "LEGAL_SELLER_NAME": "Иванов И. И.", "LEGAL_TAX_ID": "123456789012", "LEGAL_LOCATION": "Москва",
         "LEGAL_SUPPORT_EMAIL": "s@example.test", "LEGAL_EFFECTIVE_DATE": "2026-12-20", "YOOKASSA_SHOP_ID": "1", "YOOKASSA_SECRET_KEY": "k",
         "CRYPTOBOT_TOKEN": "tok"}


class PayDB(FakeDB):
    def __init__(self):
        super().__init__()
        self.intents, self.credited, self.failed = {}, {}, []

    async def create_payment_intent(self, uid, provider, key, credits, amount_minor, currency, *, idempotency_key=None, legal=None):
        for i in self.intents.values():
            if i["user_id"] == uid and i.get("idem") == idempotency_key:
                return i
        iid = f"00000000-0000-4000-8000-{len(self.intents) + 1:012d}"
        self.intents[iid] = {"id": iid, "user_id": uid, "provider": provider, "package_key": key, "credits": credits, "amount_minor": amount_minor,
                             "currency": currency, "status": "pending", "idem": idempotency_key, "legal": legal, "external_id": None}
        return self.intents[iid]

    async def set_intent_external(self, iid, external, status=None):
        self.intents[str(iid)]["external_id"] = external
        return True

    async def intent_status(self, iid, status, note=None):
        self.failed.append((str(iid), status))

    async def payment_intent(self, iid):
        return self.intents.get(str(iid))

    async def credit_stars_payment(self, uid, credits, amount, charge, *, intent_id=None, currency="XTR", provider="telegram_stars", reason=None):
        intent = self.intents[str(intent_id)]
        if intent["provider"] != provider or intent["amount_minor"] != amount or intent["currency"] != currency or intent["user_id"] != uid:
            raise PaymentMismatch("x")
        if charge in self.credited:
            return False
        self.credited[charge] = credits
        intent["status"] = "paid"
        return True


class Gateway:
    created = []
    payment = {}

    @classmethod
    def patch(cls):
        async def create_payment(self, intent, title, return_url, email=None):
            cls.created.append((intent, email))
            return {"id": "2f0c1e5b-000f-5000-8000-1a2b3c4d5e6f", "url": "https://yoomoney.ru/checkout/payments/v2/contract?orderId=1"}

        async def get_payment(self, pid):
            return cls.payment
        return (mock.patch.object(pg.YooKassa, "create_payment", create_payment), mock.patch.object(pg.YooKassa, "get_payment", get_payment))


class CheckoutTests(PlatformCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = PayDB
        self.db.intents, self.db.credited, self.db.failed = {}, {}, []
        Gateway.created = []
        self.env = mock.patch.dict("os.environ", LEGAL)
        self.env.start()
        self.patches = list(Gateway.patch())
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        await super().asyncTearDown()

    async def pay(self, body, method="yookassa"):
        return await self.client.post(f"/api/web/topup/{method}", json=body, headers={**ORIGIN, "X-CSRF-Token": await self.csrf()})

    async def test_consent_is_required_and_the_package_must_exist(self):
        await self.login()
        self.assertEqual((await self.pay({"package": "p1000"})).status, 400)
        self.assertEqual((await self.pay({"package": "p1000", "consent": "yes"})).status, 400)
        self.assertEqual((await self.pay({"package": "p999", "consent": True})).status, 400)
        self.assertEqual(self.db.intents, {})

    async def test_anonymous_and_unapproved_legal_cannot_pay(self):
        self.assertEqual((await self.client.post("/api/web/topup/yookassa", json={"package": "p1000", "consent": True}, headers=ORIGIN)).status, 401)
        await self.login()
        with mock.patch.dict("os.environ", {"LEGAL_APPROVED": "0"}):
            self.assertEqual((await self.pay({"package": "p1000", "consent": True})).status, 503)
        self.assertEqual(self.db.intents, {})

    async def test_checkout_freezes_server_price_and_the_legal_edition(self):
        await self.login()
        r = await self.pay({"package": "p5000", "consent": True, "credits": 99999999, "rub": 1})   # client-sent price is ignored
        body = await r.json()
        self.assertEqual((r.status, body["ok"]), (200, True))
        self.assertTrue(body["url"].startswith("https://"))
        intent = next(iter(self.db.intents.values()))
        self.assertEqual((intent["credits"], intent["amount_minor"], intent["currency"], intent["provider"]), (5000, 50000, "RUB", "yookassa"))
        self.assertEqual(len(intent["legal"]["hash"]), 64)

    async def webhook(self, status="succeeded", value="500.00", intent_id=None, event="payment.succeeded"):
        await self.login()
        await self.pay({"package": "p5000", "consent": True})
        iid = intent_id or next(iter(self.db.intents))
        Gateway.payment = {"id": "2f0c1e5b-000f-5000-8000-1a2b3c4d5e6f", "status": status, "paid": status == "succeeded",
                           "amount": {"value": value, "currency": "RUB"}, "metadata": {"intent_id": iid}}
        return await self.client.post("/api/webhooks/yookassa", json={"event": event, "object": {"id": Gateway.payment["id"]}})

    async def test_webhook_credits_once_even_when_delivered_twice(self):
        first = await self.webhook()
        second = await self.client.post("/api/webhooks/yookassa", json={"event": "payment.succeeded", "object": {"id": Gateway.payment["id"]}})
        self.assertEqual((await first.json())["result"], "credited")
        self.assertEqual((await second.json())["result"], "duplicate")
        self.assertEqual(self.db.credited, {"yk:2f0c1e5b-000f-5000-8000-1a2b3c4d5e6f": 5000})

    async def test_webhook_never_trusts_the_body_amount_or_status(self):
        resp = await self.webhook(value="1.00")                                   # the API says 1 RUB for a 500 RUB intent
        self.assertEqual((await resp.json())["result"], "mismatch")
        self.assertEqual(self.db.credited, {})

    async def test_pending_and_cancelled_payments_credit_nothing(self):
        await self.webhook(status="pending")
        self.assertEqual(self.db.credited, {})
        resp = await self.client.post("/api/webhooks/yookassa", json={"event": "payment.canceled", "object": {"id": "2f0c1e5b-000f-5000-8000-1a2b3c4d5e6f"}})
        Gateway.payment["status"] = "canceled"
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.db.credited, {})

    async def test_crypto_webhook_needs_a_valid_signature(self):
        body = json.dumps({"update_type": "invoice_paid", "payload": {"invoice_id": 7}}).encode()
        bad = await self.client.post("/api/webhooks/cryptobot", data=body, headers={"crypto-pay-api-signature": "00"})
        self.assertEqual(bad.status, 403)
        key = hashlib.sha256(b"tok").digest()
        sig = hmac.new(key, body, hashlib.sha256).hexdigest()
        with mock.patch.object(pg.CryptoPay, "get_invoice", mock.AsyncMock(return_value={"status": "active", "invoice_id": 7})):
            ok = await self.client.post("/api/webhooks/cryptobot", data=body, headers={"crypto-pay-api-signature": sig})
        self.assertEqual(ok.status, 200)
        self.assertEqual(self.db.credited, {})


class GatewayUnitTests(unittest.TestCase):
    def test_receipt_and_money_shapes(self):
        intent = {"amount_minor": 50000}
        receipt = pg.YooKassa.receipt(intent, "GPT Studio", "a@b.test")
        self.assertEqual(receipt["items"][0]["amount"], {"value": "500.00", "currency": "RUB"})
        self.assertEqual((receipt["items"][0]["payment_subject"], receipt["items"][0]["payment_mode"]), ("service", "full_payment"))
        self.assertIsNone(pg.YooKassa.receipt(intent, "x", None))
        self.assertEqual(pg.minor_from("500.00"), 50000)

    def test_yookassa_ip_ranges(self):
        self.assertTrue(pg.yookassa_ip_ok("185.71.76.5"))
        self.assertFalse(pg.yookassa_ip_ok("8.8.8.8"))
        self.assertFalse(pg.yookassa_ip_ok("not an ip"))


if __name__ == "__main__":
    unittest.main()
