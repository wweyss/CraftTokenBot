import os
import unittest
from decimal import Decimal
from unittest import mock

import ai_provider as ap
import models_catalog as mc
import provider_registry as reg
import provider_routing as pr

CFG = ap.AIConfig("or-key", ())
RESULT = ap.TextResult("ok", {}, "", "stop")


def env(**values):
    base = {k: "" for k in ("DEEPSEEK_API_KEY", "REQUESTY_API_KEY", "PROXYAPI_API_KEY", "PROVIDER_MODEL_IDS_JSON", "PROVIDER_COSTS_JSON")}
    return mock.patch.dict(os.environ, {**base, "OPENROUTER_API_KEY": "or-key", **values})


class RegistryTests(unittest.TestCase):
    def test_missing_keys_skip_links_without_crashing(self):
        with env():
            self.assertEqual(reg.text_chain("deepseek/deepseek-chat"), ["openrouter"])
            self.assertEqual(reg.text_chain("anthropic/claude-haiku-5.5"), ["openrouter"])

    def test_deepseek_primary_then_openrouter(self):
        with env(DEEPSEEK_API_KEY="d"):
            self.assertEqual(reg.text_chain("deepseek/deepseek-chat"), ["deepseek", "openrouter"])
            self.assertEqual(reg.link_model("deepseek", "deepseek/deepseek-chat"), "deepseek-chat")
            self.assertEqual(reg.text_chain("deepseek/deepseek-v4.1-flash-1214"), ["openrouter"])   # no verified direct id: link skipped

    def test_flagship_chain_needs_verified_ids(self):
        ids = '{"requesty": {"anthropic/claude-haiku-5.5": "r-id"}, "proxyapi": {"anthropic/claude-haiku-5.5": "p-id"}}'
        with env(REQUESTY_API_KEY="r", PROXYAPI_API_KEY="p"):
            self.assertEqual(reg.text_chain("anthropic/claude-haiku-5.5"), ["openrouter"])
        with env(REQUESTY_API_KEY="r", PROXYAPI_API_KEY="p", PROVIDER_MODEL_IDS_JSON=ids):
            self.assertEqual(reg.text_chain("anthropic/claude-haiku-5.5"), ["openrouter", "requesty", "proxyapi"])

    def test_proxyapi_bypasses_xray_and_status_has_no_secret(self):
        self.assertFalse(reg.use_proxy("proxyapi"))
        self.assertTrue(all(reg.use_proxy(p) for p in ("openrouter", "deepseek", "requesty", "kie", "fal")))
        with env(DEEPSEEK_API_KEY="very-secret"):
            self.assertNotIn("very-secret", repr(reg.status()))
            self.assertEqual([p["id"] for p in reg.status()], list(reg.ORDER))

    def test_http_base_url_is_ignored(self):
        with env(DEEPSEEK_BASE_URL="http://evil.example"):
            self.assertTrue(reg.chat_url("deepseek").startswith("https://api.deepseek.com"))


class ChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_fallback_after_unknown_outcome(self):
        calls = []

        async def first():
            calls.append("a")
            raise ap.UnknownOutcome("maybe paid")

        async def second():
            calls.append("b")
            return "x"
        with self.assertRaises(ap.UnknownOutcome):
            await pr.run_chain("k", {"a": first, "b": second}, "a", chain=["a", "b"])
        self.assertEqual(calls, ["a"])

    async def test_transient_falls_back_and_is_recorded(self):
        async def bad():
            raise ap.TransientError("busy")

        async def good():
            return "x"
        holder = {}
        token = ap.PROVIDER_USED.set(holder)
        try:
            result, provider = await pr.run_chain("k2", {"a": bad, "b": good}, "a", chain=["a", "b"])
        finally:
            ap.PROVIDER_USED.reset(token)
            pr._down.clear()
        self.assertEqual((result, provider), ("x", "b"))
        self.assertEqual(holder, {"provider": "b", "fallback": True})

    async def test_fallback_above_reserved_ceiling_is_skipped(self):
        async def bad():
            raise ap.TransientError("busy")

        async def pricey():
            raise AssertionError("must not be called")
        with env(PROVIDER_COSTS_JSON='{"k3": {"b": 0.50, "a": 0.02}}'):
            with self.assertRaises(ap.TransientError):
                await pr.run_chain("k3", {"a": bad, "b": pricey}, "a", chain=["a", "b"], max_usd=Decimal("0.10"))
        pr._down.clear()

    async def test_unknown_cost_is_not_guessed(self):
        self.assertTrue(pr.cost_ok("nokey", "b", Decimal("0.01")))
        with env(PROVIDER_COSTS_JSON='{"k": {"b": 0.05}}'):
            self.assertTrue(pr.cost_ok("k", "b", Decimal("0.05")))
            self.assertFalse(pr.cost_ok("k", "b", Decimal("0.04")))


class TextChainTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        pr._down.clear()

    async def test_deepseek_failure_falls_back_to_openrouter_through_xray(self):
        seen = []

        async def fake(config, model, mode, context, prompt, url=ap.URL, **options):
            seen.append((url, model, options.get("vendor"), options.get("use_proxy")))
            if "deepseek" in url:
                raise ap.TransientError("busy")
            return RESULT
        holder = {}
        token = ap.PROVIDER_USED.set(holder)
        try:
            with env(DEEPSEEK_API_KEY="d"), mock.patch.object(ap, "_generate_once", fake), mock.patch.object(ap, "with_retry", lambda call, attempts=3: call()):
                out = await ap.generate_with_usage(CFG, "deepseek/deepseek-chat", "fast", [], "q")
        finally:
            ap.PROVIDER_USED.reset(token)
        self.assertEqual(out, RESULT)
        self.assertEqual([s[1] for s in seen], ["deepseek-chat", "deepseek/deepseek-chat"])
        self.assertEqual(seen[0][2:], ("deepseek", True))
        self.assertEqual(holder, {"provider": "openrouter", "fallback": True})

    async def test_unknown_outcome_never_reaches_the_next_link(self):
        seen = []

        async def fake(config, model, mode, context, prompt, url=ap.URL, **options):
            seen.append(url)
            raise ap.UnknownOutcome("maybe paid")
        with env(DEEPSEEK_API_KEY="d"), mock.patch.object(ap, "_generate_once", fake), mock.patch.object(ap, "with_retry", lambda call, attempts=3: call()):
            with self.assertRaises(ap.UnknownOutcome):
                await ap.generate_with_usage(CFG, "deepseek/deepseek-chat", "fast", [], "q")
        self.assertEqual(len(seen), 1)

    async def test_request_error_is_not_resent_to_another_provider(self):
        seen = []

        async def fake(config, model, mode, context, prompt, url=ap.URL, **options):
            seen.append(url)
            error = ap.AIError("bad request")
            error.status = 400
            raise error
        with env(DEEPSEEK_API_KEY="d"), mock.patch.object(ap, "_generate_once", fake), mock.patch.object(ap, "with_retry", lambda call, attempts=3: call()):
            with self.assertRaises(ap.AIError):
                await ap.generate_with_usage(CFG, "deepseek/deepseek-chat", "fast", [], "q")
        self.assertEqual(len(seen), 1)

    async def test_fallback_link_above_ceiling_is_skipped(self):
        seen = []

        async def fake(config, model, mode, context, prompt, url=ap.URL, **options):
            seen.append(url)
            raise ap.TransientError("busy")
        holder = {"max_usd": Decimal("0.01")}
        token = ap.PROVIDER_USED.set(holder)
        try:
            with env(DEEPSEEK_API_KEY="d", PROVIDER_COSTS_JSON='{"text:deepseek/deepseek-chat": {"openrouter": 0.9}}'), \
                    mock.patch.object(ap, "_generate_once", fake), mock.patch.object(ap, "with_retry", lambda call, attempts=3: call()):
                with self.assertRaises(ap.TransientError):
                    await ap.generate_with_usage(CFG, "deepseek/deepseek-chat", "fast", [], "q")
        finally:
            ap.PROVIDER_USED.reset(token)
        self.assertEqual(len(seen), 1)

    def test_direct_request_body_has_no_openrouter_fields(self):
        body = ap.request_body(CFG, "deepseek-chat", "fast", [], "q", vendor="deepseek", reasoning=True, reasoning_mode="toggleable")
        self.assertEqual(body["model"], "deepseek-chat")
        self.assertFalse({"usage", "reasoning", "provider"} & set(body))


if __name__ == "__main__":
    unittest.main()
