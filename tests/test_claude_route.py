import base64
import os
import unittest
from unittest.mock import patch

from ai_provider import (AIConfig, AIError, CLAUDE_MODEL, GPT_OSS_MODEL, IMAGE_MODEL, MISTRAL_MODEL,
                         image_request_body, parse_image, proxy_url, request_body)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16


def data_url(raw, mime="image/png"):
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


class OpenRouterTests(unittest.TestCase):
    def config(self, **overrides):
        env = {"OPENROUTER_API_KEY": "test-not-a-real-key"}
        env.update(overrides)
        with patch.dict(os.environ, env, clear=True):
            return AIConfig.from_env()

    def test_no_key_means_no_ai(self):
        self.assertIsNone(self.config(OPENROUTER_API_KEY=""))

    def test_routes_open_to_everyone(self):
        config = self.config()
        routes = config.routes()
        self.assertEqual(set(routes), {"primary", "gpt", "claude"})
        self.assertEqual(routes["primary"].model, MISTRAL_MODEL)
        self.assertEqual(routes["gpt"].model, GPT_OSS_MODEL)
        self.assertEqual(routes["claude"].model, CLAUDE_MODEL)
        self.assertGreater(routes["claude"].price(), routes["primary"].price())

    def test_text_body_has_no_trial_caps(self):
        body = request_body(self.config(), "fast", [], "hi")
        self.assertEqual(body["model"], MISTRAL_MODEL)
        self.assertNotIn("provider", body)
        self.assertEqual(body["messages"][-1], {"role": "user", "content": "hi"})

    def test_providers_restrict_routing(self):
        body = request_body(self.config(OPENROUTER_PROVIDERS="anthropic"), "fast", [], "hi")
        self.assertEqual(body["provider"], {"only": ["anthropic"], "allow_fallbacks": False})

    def test_proxy_from_env(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(proxy_url())
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://xray-client:1081"}, clear=True):
            self.assertEqual(proxy_url(), "http://xray-client:1081")
        with patch.dict(os.environ, {"HTTPS_PROXY": "ftp://x"}, clear=True):
            with self.assertRaises(ValueError):
                proxy_url()

    def test_image_body(self):
        config = self.config()
        body = image_request_body(config, " cat ", "16:9")
        self.assertEqual(body["model"], IMAGE_MODEL)
        self.assertEqual(body["modalities"], ["image", "text"])
        self.assertEqual(body["image_config"], {"aspect_ratio": "16:9"})
        self.assertEqual(body["messages"][0]["content"], "cat")
        flux = self.config(OPENROUTER_IMAGE_MODEL="black-forest-labs/flux.1-schnell")
        self.assertEqual(image_request_body(flux, "cat")["modalities"], ["image"])
        with self.assertRaises(AIError):
            image_request_body(config, "")
        with self.assertRaises(AIError):
            image_request_body(config, "cat", "4:3")

    def test_parse_image(self):
        payload = {"choices": [{"message": {"images": [{"image_url": {"url": data_url(PNG)}}]}}]}
        self.assertEqual(parse_image(payload).data, PNG)
        for bad in ({}, {"error": {"message": "x"}}, {"choices": [{"message": {"content": "no image"}}]},
                    {"choices": [{"message": {"images": [{"image_url": {"url": "https://evil/x.png"}}]}}]},
                    {"choices": [{"message": {"images": [{"image_url": {"url": data_url(b"not an image")}}]}}]}):
            with self.assertRaises(AIError):
                parse_image(bad)


if __name__ == "__main__":
    unittest.main()
