"""openai/gpt-image-* go through /images/generations and /images/edits; reference requests retry one transient failure."""
import base64
import unittest
from unittest import mock

import ai_provider as ai

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000002000000020802000000fdd49a730000001249444154789c633cc1c5c5c0c0c0c40006000b3800e03193e22f0000000049454e44ae426082")


class Routing(unittest.IsolatedAsyncioTestCase):
    def test_gpt_image_models_use_the_images_api(self):
        self.assertTrue(ai.uses_images_api("openai/gpt-image-2"))
        self.assertTrue(ai.uses_images_api("openai/gpt-image-2.6-flare"))
        self.assertFalse(ai.uses_images_api("google/gemini-3-pro-image-preview"))

    def test_no_photos_goes_to_generations(self):
        url, body = ai.images_api_request("openai/gpt-image-2", "кот", "16:9")
        self.assertEqual(url, ai.IMAGES_URL)
        self.assertTrue(url.endswith("/api/v1/images/generations"))
        self.assertEqual((body["model"], body["size"], "images" in body, "messages" in body), ("openai/gpt-image-2", "1536x1024", False, False))

    def test_photos_go_to_edits_and_are_limited_to_three(self):
        url, body = ai.images_api_request("openai/gpt-image-2", "кот", "1:1", [(PNG, "image/png")] * 3)
        self.assertTrue(url.endswith("/api/v1/images/edits"))
        self.assertEqual(len(body["images"]), 3)
        self.assertTrue(body["images"][0]["image_url"].startswith("data:image/"))
        with self.assertRaises(ai.AIError):
            ai.images_api_request("openai/gpt-image-2", "кот", "1:1", [(PNG, "image/png")] * 4)

    def test_response_data_b64_and_url_are_parsed(self):
        out = ai.parse_image({"data": [{"b64_json": base64.b64encode(PNG).decode()}]})
        self.assertEqual(out.data, PNG)
        self.assertEqual(ai._image_ref({"data": [{"url": "https://x.example/a.png"}]}), "https://x.example/a.png")

    async def test_generate_image_posts_to_the_right_endpoint(self):
        seen = []

        async def once(config, body, url=ai.URL):
            seen.append(url)
            return ai.ImageResult(PNG)
        with mock.patch.object(ai, "_image_once", once):
            await ai.generate_image(None, "openai/gpt-image-2", "кот")
            await ai.generate_image(None, "openai/gpt-image-2", "кот", refs=[(PNG, "image/png")])
            await ai.generate_image(None, "google/gemini-3-pro-image-preview", "кот")
        self.assertEqual(seen, [ai.IMAGES_URL, ai.IMAGES_EDIT_URL, ai.URL])


class RefRetry(unittest.IsolatedAsyncioTestCase):
    async def run_with(self, errors, refs):
        calls, sleeps = [], []

        async def once(config, body, url=ai.URL):
            calls.append(1)
            if errors and len(calls) <= len(errors):
                raise errors[len(calls) - 1]
            return ai.ImageResult(PNG)

        async def sleep(d):
            sleeps.append(d)
        with mock.patch.object(ai, "_image_once", once), mock.patch.object(ai.asyncio, "sleep", sleep):
            try:
                await ai.generate_image(None, "google/gemini-3-pro-image-preview", "кот", refs=refs)
                ok = True
            except ai.AIError as exc:
                ok = exc
        return ok, len(calls), sleeps

    async def test_one_retry_after_two_seconds_for_a_transient_failure(self):
        err = ai.TransientError("x")
        err.raw = "HTTP 503: upstream"
        ok, calls, sleeps = await self.run_with([err], [(PNG, "image/png")])
        self.assertEqual((ok, calls, sleeps), (True, 2, [2.0]))

    async def test_second_failure_keeps_the_raw_status(self):
        e1, e2 = ai.TransientError("x"), ai.TransientError("x")
        e1.raw = e2.raw = "HTTP 502: bad gateway"
        ok, calls, _ = await self.run_with([e1, e2], [(PNG, "image/png")])
        self.assertEqual(calls, 2)
        self.assertEqual(ok.raw, "HTTP 502: bad gateway")

    async def test_unknown_outcome_is_never_resent(self):
        ok, calls, _ = await self.run_with([ai.UnknownOutcome("t")], [(PNG, "image/png")])
        self.assertEqual(calls, 1)

    async def test_plain_provider_refusal_is_not_retried(self):
        ok, calls, _ = await self.run_with([ai.AIError("refused")], [(PNG, "image/png")])
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
