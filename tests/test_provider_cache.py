import os
import unittest
from decimal import Decimal
from unittest import mock

import ai_provider as ap
import models_catalog as mc
import pricing

CFG = ap.AIConfig("k", ())


class PromptCacheTests(unittest.TestCase):
    def test_stable_prefix_dynamic_parts_last(self):
        a = ap.request_body(CFG, "deepseek/deepseek-chat", "fast", [], "q", model_name="Model A", length="short")["messages"][0]["content"]
        b = ap.request_body(CFG, "deepseek/deepseek-chat", "fast", [], "q", model_name="Model B", length="long")["messages"][0]["content"]
        common = len(os.path.commonprefix([a, b]))
        self.assertGreater(common, len(a) - 260)   # only the tail (model name + length hint) differs
        self.assertIn("Model A", a)

    def test_explicit_breakpoints_only_above_threshold(self):
        big = [{"role": "user", "content": "x" * 3000}, {"role": "assistant", "content": "y" * 3000}]
        body = ap.request_body(CFG, "anthropic/claude-haiku-5.5", "fast", big, "new", prompt_cache="explicit")
        marked = [m for m in body["messages"] if isinstance(m["content"], list)]
        self.assertEqual(len(marked), 2)   # system + last history message; the new user turn is never cached
        self.assertEqual(marked[0]["content"][0]["cache_control"], {"type": "ephemeral"})
        self.assertIsInstance(body["messages"][-1]["content"], str)
        self.assertIsInstance(big[0]["content"], str)   # the history passed in is not mutated
        small = ap.request_body(CFG, "anthropic/claude-haiku-5.5", "fast", [], "new", prompt_cache="explicit")
        self.assertTrue(all(isinstance(m["content"], str) for m in small["messages"]))
        auto = ap.request_body(CFG, "deepseek/deepseek-chat", "fast", big, "new", prompt_cache="auto")
        self.assertTrue(all(isinstance(m["content"], str) for m in auto["messages"]))

    def test_cache_mode_by_vendor(self):
        self.assertEqual(mc.cache_mode(mc.ALL["haiku"]), "explicit")
        self.assertEqual(mc.cache_mode(mc.ALL["primary"]), "auto")

    def test_api_cost_cache_hit_is_not_discounted_without_a_verified_factor(self):
        usage = {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200}
        rates = (Decimal("0.000001"), Decimal("0.000002"))
        with mock.patch.dict(os.environ, {"PROMPT_CACHE_HIT_FACTOR": ""}):
            self.assertEqual(pricing.api_cost(usage, rates), (Decimal("0.0012"), True))
        with mock.patch.dict(os.environ, {"PROMPT_CACHE_HIT_FACTOR": "0.1"}):
            self.assertEqual(pricing.api_cost(usage, rates)[0], Decimal("0.00048"))
        with mock.patch.dict(os.environ, {"PROMPT_CACHE_HIT_FACTOR": "5"}):   # a factor above 1 is never trusted
            self.assertEqual(pricing.api_cost(usage, rates)[0], Decimal("0.0012"))
        self.assertEqual(pricing.api_cost({**usage, "cost": "0.0003"}, rates), (Decimal("0.0003"), False))   # real cost always wins

    def test_provider_note(self):
        holder = {}
        token = ap.PROVIDER_USED.set(holder)
        try:
            ap.note_provider("kie")
        finally:
            ap.PROVIDER_USED.reset(token)
        self.assertEqual(holder, {"provider": "kie", "fallback": False})
        ap.note_provider("x")   # outside a job: no-op, no error


if __name__ == "__main__":
    unittest.main()
