import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import urlencode

from mini_app import parse_payload, safe_webapp_url, verify_init_data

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

    def test_webapp_url_rejects_local(self):
        self.assertIsNone(safe_webapp_url("https://app.local/"))
        self.assertTrue(safe_webapp_url("https://example.com/app"))


if __name__ == "__main__":
    unittest.main()
