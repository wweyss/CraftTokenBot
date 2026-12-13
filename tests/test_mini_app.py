import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import urlencode

from urllib.parse import parse_qs, urlsplit

from mini_app import build_profile_url, credits_text, parse_payload, safe_webapp_url, verify_init_data, verify_profile_payload, verify_webapp_sender

TOKEN = "123:TEST"


def signed(user_id=7, age=0, token=TOKEN):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": user_id})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class MiniAppTests(unittest.TestCase):
    def test_valid_signature(self):
        self.assertEqual(verify_init_data(signed(), TOKEN), 7)

    def test_rejects_forged_stale_and_wrong_bot(self):
        with self.assertRaises(ValueError):
            verify_init_data(signed().replace("%22id%22%3A+7", "%22id%22%3A+8"), TOKEN)
        with self.assertRaises(ValueError):
            verify_init_data(signed(age=7200), TOKEN)
        with self.assertRaises(ValueError):
            verify_init_data(signed(token="1:OTHER"), TOKEN)
        with self.assertRaises(ValueError):
            verify_init_data("", TOKEN)

    def test_payload_requires_init_data(self):
        with self.assertRaises(ValueError):
            parse_payload('{"action": "open_chat"}')
        self.assertEqual(parse_payload('{"action": "open_chat", "init_data": "x"}')["action"], "open_chat")

    def test_topup_accepts_only_known_package_and_existing_auth_field(self):
        for key in ("p100", "p300", "p650", "p1400", "p2800"):
            data = {"action": "topup", "package": key, "init_data": signed()}
            self.assertEqual(parse_payload(json.dumps(data)), data)
        for key in ("p999", None, [], {}, 100):
            with self.assertRaises(ValueError):
                parse_payload(json.dumps({"action": "topup", "package": key, "init_data": "x"}))
        for bad in ({"action": "topup", "package": "p100"},
                    {"action": "topup", "package": "p100", "init_data": "x", "stars": 1}):
            with self.assertRaises(ValueError):
                parse_payload(json.dumps(bad))

    def test_preview_accepts_known_image_model_only(self):
        base = {"action": "preview", "prompt": " cat ", "ratio": "1:1", "init_data": "x"}
        self.assertEqual(parse_payload(json.dumps(base))["prompt"], "cat")
        self.assertEqual(parse_payload(json.dumps({**base, "model": "flux"}))["model"], "flux")
        for bad in ({**base, "model": "claude"}, {**base, "model": "x/y"}, {**base, "price": 1}):
            with self.assertRaises(ValueError):
                parse_payload(json.dumps(bad))

    def test_keyboard_auth_signed_snapshot(self):
        q = parse_qs(urlsplit(build_profile_url("https://example.com/app", {"id": 7}, TOKEN, now=1000)).query)
        payload = {"action": "topup", "package": "p100", "init_data": "",
                   "profile_data": q["data"][0], "profile_sig": q["sig"][0]}
        parsed = parse_payload(json.dumps(payload))
        self.assertEqual(verify_webapp_sender(parsed, 7, TOKEN, now=1030), 7)
        for bad, sender, now in ((parsed, 8, 1030), (parsed, 7, 4601),
                                  (dict(parsed, profile_sig="0"*32), 7, 1030),
                                  (dict(parsed, profile_data=parsed["profile_data"]+"A"), 7, 1030),
                                  (dict(parsed, init_data="invalid"), 7, 1030),
                                  ({"init_data": ""}, 7, 1030)):
            with self.assertRaises(ValueError):
                verify_webapp_sender(bad, sender, TOKEN, now=now)
        with self.assertRaises(ValueError):
            parse_payload(json.dumps(dict(payload, profile_sig=None)))
        preview = dict(payload, action="preview", prompt=" test ", ratio="1:1")
        del preview["package"]
        self.assertEqual(parse_payload(json.dumps(preview))["profile_sig"], payload["profile_sig"])

    def test_webapp_url_rejects_local(self):
        self.assertIsNone(safe_webapp_url("https://app.local/"))
        self.assertTrue(safe_webapp_url("https://example.com/app"))


    def test_profile_url_roundtrip(self):
        profile = {"id": 7, "name": "Иван", "username": "ivan", "balance": 100, "catalog": [{"key": "primary", "kind": "text", "name": "DeepSeek V4", "price": 2, "from": True}]}
        url = build_profile_url("https://example.github.io/app/", profile, TOKEN, now=1000)
        q = parse_qs(urlsplit(url).query)
        body = verify_profile_payload(q["data"][0], q["sig"][0], TOKEN, max_age=60, now=1030)
        self.assertEqual((body["name"], body["balance"], body["catalog"][0]["price"], body["catalog"][0]["from"]), ("Иван", 100, 2, True))
        self.assertEqual(urlsplit(url).fragment, "")

    def test_profile_url_rejects_tampering_and_bad_base(self):
        url = build_profile_url("https://example.com/app?x=1", {"id": 7, "balance": 1}, TOKEN, now=1000)
        q = parse_qs(urlsplit(url).query)
        self.assertEqual(q["x"], ["1"])
        with self.assertRaises(ValueError):
            verify_profile_payload(q["data"][0] + "A", q["sig"][0], TOKEN)
        with self.assertRaises(ValueError):
            verify_profile_payload(q["data"][0], q["sig"][0], "1:OTHER")
        with self.assertRaises(ValueError):
            verify_profile_payload(q["data"][0], q["sig"][0], TOKEN, max_age=60, now=5000)
        self.assertIsNone(build_profile_url("http://example.com/", {}, TOKEN))
        self.assertIsNone(build_profile_url("https://example.com/", {}, ""))

    def test_credit_formats(self):
        from mini_app import credits_full
        self.assertEqual(credits_text(18), "🪙 18")
        self.assertEqual(credits_text(0), "🪙 0")
        self.assertEqual(credits_text(-5, sign=True), "🪙 -5")
        self.assertEqual(credits_text(3, sign=True), "🪙 +3")
        cases = {0: "0 кредитов (CR)", 1: "1 кредит (CR)", 2: "2 кредита (CR)", 5: "5 кредитов (CR)", 11: "11 кредитов (CR)",
                 21: "21 кредит (CR)", 24: "24 кредита (CR)", 100: "100 кредитов (CR)", 112: "112 кредитов (CR)"}
        for n, text in cases.items():
            self.assertEqual(credits_full(n), text)


if __name__ == "__main__":
    unittest.main()
