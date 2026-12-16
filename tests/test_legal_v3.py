import os
import unittest
from unittest.mock import patch
from pathlib import Path

import legal_docs as docs


class LegalTests(unittest.TestCase):
    def test_incomplete(self):
        with patch.dict(os.environ, {"LEGAL_APPROVED": "1", "LEGAL_SELLER_NAME": "Secret"}, clear=True):
            for name in docs.DOCS:
                page = docs.render(name)
                self.assertIn("ЧЕРНОВИК", page)
                self.assertNotIn("Secret", page)
                self.assertNotIn("Внутреннее задание", page)
            self.assertIsNone(docs.render("../offer"))

    def test_public(self):
        env = dict(LEGAL_APPROVED="1", LEGAL_SUPPORT_EMAIL="a@example.org", LEGAL_INFO_EMAIL="b@example.org",
                   LEGAL_EFFECTIVE_DATE="2025-01-01", LEGAL_TAX_ID="000000000000", LEGAL_LOCATION="Town",
                   LEGAL_SELLER_NAME="A <X>", LEGAL_SUPPORT_BOT="example_bot", LEGAL_ADDRESS="St",
                   LEGAL_SUPPORT_HOURS="Daily")
        with patch.dict(os.environ, env, clear=True):
            digest = docs.snapshot()[-1]
            for name in docs.DOCS:
                page = docs.render(name)
                self.assertNotIn("{{", page)
                self.assertIn("A &lt;X&gt;", page)
                self.assertIn("https://t.me/example_bot", page)
                self.assertIn(digest[:12], page)
            self.assertEqual(docs.render("tariffs").count("<tr>"), 5)
            os.environ["LEGAL_ADDRESS"] = "New"
            self.assertNotEqual(docs.snapshot()[-1], digest)
            os.environ["LEGAL_EFFECTIVE_DATE"] = "2099-12-31"
            self.assertFalse(docs.snapshot()[2])

    def test_interfaces(self):
        for name in ("app.html", "landing.html", "index.html", "docs/index.html"):
            page = (docs.ROOT.parent / name).read_text(encoding="utf-8")
            for key in docs.DOCS:
                self.assertIn("/legal/" + key, page)
