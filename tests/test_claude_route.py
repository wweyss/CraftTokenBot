import os
import unittest
from unittest.mock import patch

from ai_provider import AIConfig, CLAUDE_MODEL, GPT_OSS_MODEL, request_body


class ClaudeRouteTests(unittest.TestCase):
    def config(self, **overrides):
        env = {
            "OPENROUTER_API_KEY": "test-not-a-real-key",
            "OPENROUTER_MODEL": "mistral-nemo",
            "OPENROUTER_PROVIDERS": "io-net",
            "OPENROUTER_TRIAL_ONLY": "1",
            "TEST_USER_IDS": "123",
        }
        env.update(overrides)
        with patch.dict(os.environ, env, clear=True):
            return AIConfig.from_env()

    def test_default_preserves_cheap_route(self):
        config = self.config()
        self.assertNotIn("claude", config.routes())
        body = request_body(config, "fast", [], "test")
        self.assertEqual(body["provider"]["max_price"], {"prompt": 0.05, "completion": 0.05})
        self.assertEqual(body["max_tokens"], 400)

    def test_paid_route_is_explicit_and_bounded(self):
        config = self.config(OPENROUTER_CLAUDE_TEST="1", OPENROUTER_GPT_OSS_PROVIDER="darkbloom")
        routes = config.routes()
        self.assertEqual(set(routes), {"primary", "gpt", "claude"})
        self.assertEqual(routes["gpt"].model, GPT_OSS_MODEL)
        self.assertEqual(routes["primary"].providers, ("io-net",))
        claude = routes["claude"]
        self.assertTrue(claude.trial)
        self.assertEqual(claude.testers, frozenset({123}))
        body = request_body(claude, "fast", [], "test")
        self.assertEqual(body["model"], CLAUDE_MODEL)
        self.assertEqual(body["max_tokens"], 1000)
        self.assertEqual(body["provider"]["only"], ["anthropic"])
        self.assertFalse(body["provider"]["allow_fallbacks"])
        self.assertEqual(body["provider"]["max_price"], {"prompt": 3, "completion": 15})
        self.assertEqual(request_body(routes["gpt"], "fast", [], "test")["provider"]["max_price"], {"prompt": 0.05, "completion": 0.10})

    def test_paid_route_needs_real_openrouter_setting(self):
        with self.assertRaises(ValueError):
            self.config(OPENROUTER_API_KEY="", GETAPI_API_KEY="legacy", OPENROUTER_CLAUDE_TEST="1")
        with self.assertRaises(ValueError):
            self.config(OPENROUTER_CLAUDE_TEST="yes")



if __name__ == "__main__":
    unittest.main()
