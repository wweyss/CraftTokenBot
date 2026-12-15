"""Provider request/response audit (OpenRouter + fal.ai), reference compression in every photo mode, the audited reference matrix,
guaranteed refunds on provider refusals and the 2026-12-15 models (GPT Image 2.6, Veo 3.1, Runway Gen-4.5, Perplexity Sonar). No network."""
import base64
import io
import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image

import ai_provider as ap
import fal_client as fal
import models_catalog as mc
import web_jobs
from ai_provider import AIError
from pricing import fixed_price, text_price
from test_sprint6_jobs import REAL_PNG, JobCase


def heavy(size=(3000, 2000), orientation=None):
    out = io.BytesIO()
    image = Image.effect_noise(size, 80).convert("RGB")
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    image.save(out, "JPEG", quality=92, exif=exif)
    return out.getvalue()


def decoded(url):
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


class FakeResponse:
    def __init__(self, status, payload=None, text=None):
        self.status = status
        body = text if text is not None else json.dumps(payload or {})
        self.content = SimpleNamespace(read=AsyncMock(return_value=body.encode()))
        self.text = AsyncMock(return_value=body)


# ------------------------------------------------------------------ OpenRouter request / response audit
class OpenRouterRequestTests(unittest.TestCase):
    def test_image_body_follows_the_chat_image_spec(self):
        body = ap.image_request_body("openai/gpt-image-2.6-flare", "кот", "16:9")
        self.assertEqual((body["modalities"], body["image_config"], body["stream"]), (["image", "text"], {"aspect_ratio": "16:9"}, False))
        self.assertNotIn("image_config", ap.image_request_body("openai/gpt-image-2.6-flare", "кот", "auto"))  # auto: the model decides
        self.assertEqual(ap.image_request_body("black-forest-labs/flux.2-pro", "кот")["modalities"], ["image"])  # image-only family
        self.assertEqual(ap.image_request_body("sourceful/riverflow-v2-pro", "кот")["modalities"], ["image"])

    def test_one_to_four_references_are_compressed_and_the_fifth_is_refused(self):
        refs = [(heavy(), "image/jpeg")] * 3
        parts = ap.image_request_body("google/gemini-3-pro-image-preview", "кот", "auto", refs)["messages"][0]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": "кот"})
        self.assertEqual(len(parts), 4)
        for part in parts[1:]:
            self.assertEqual(part["type"], "image_url")
            self.assertLessEqual(max(decoded(part["image_url"]["url"]).size), ap.REF_MAX_SIDE)
        with self.assertRaises(AIError):
            ap.image_request_body("google/gemini-3-pro-image-preview", "кот", "auto", [(REAL_PNG, "image/png")] * 5)
        with self.assertRaises(AIError):
            ap.image_request_body("google/gemini-3-pro-image-preview", "кот", "auto", [(REAL_PNG, "image/gif")])

    def test_photo_editor_compresses_references_and_applies_exif(self):
        data = heavy((3000, 2000), orientation=6)  # stored sideways: the camera rotated it by 90 degrees
        body = ap.edit_request_body("google/gemini-3-pro-image", "правка", [(data, "image/jpeg"), (REAL_PNG, "image/png")])
        parts = body["messages"][0]["content"]
        self.assertEqual((parts[0]["text"], len(parts), body["modalities"]), ("правка", 3, ["image", "text"]))
        first = decoded(parts[1]["image_url"]["url"])
        self.assertLessEqual(max(first.size), ap.REF_MAX_SIDE)
        self.assertGreater(first.size[1], first.size[0])  # EXIF orientation applied: now portrait (was landscape on disk)
        self.assertLess(len(parts[1]["image_url"]["url"]), len(base64.b64encode(data)))
        self.assertEqual(ap.edit_request_body("google/gemini-3-pro-image", "x", data)["messages"][0]["content"][1]["type"], "image_url")  # bytes form
        for bad in ([], [(REAL_PNG, "image/png")] * 3, [(b"", "image/png")], [(REAL_PNG, "image/bmp")]):
            with self.assertRaises(AIError):
                ap.edit_request_body("google/gemini-3-pro-image", "x", bad)

    def test_video_body_follows_the_video_spec(self):
        silent = ap.video_request_body("alibaba/wan-3.0", "волна", 5, "480p")
        self.assertEqual((silent["generate_audio"], silent["resolution"], silent["duration"]), (False, "480p", 5))
        self.assertNotIn("frame_images", silent)
        self.assertNotIn("provider", silent)
        sound = ap.video_request_body("google/veo-3.1-fast", "волна", 4, "720p", audio=True)
        self.assertTrue(sound["generate_audio"])
        self.assertNotIn("provider", sound)  # no photo, no person option
        framed = ap.video_request_body("google/veo-3.1-fast", "волна", 4, "720p", (heavy(), "image/jpeg"), audio=True)
        frame = framed["frame_images"][0]
        self.assertEqual(frame["frame_type"], "first_frame")
        self.assertLessEqual(max(decoded(frame["image_url"]["url"]).size), ap.REF_MAX_SIDE)
        self.assertEqual(framed["provider"]["options"]["google-vertex"]["parameters"], {"personGeneration": "allow_adult"})
        other = ap.video_request_body("runway/gen-4.5", "волна", 5, "720p", (REAL_PNG, "image/png"))
        self.assertNotIn("provider", other)  # the option is sent only to the family that lists it
        with self.assertRaises(AIError):
            ap.video_request_body("runway/gen-4.5", "волна", 5, "720p", (REAL_PNG, "image/bmp"))


class OpenRouterResponseTests(unittest.TestCase):
    URL = "data:image/png;base64," + base64.b64encode(REAL_PNG).decode()

    def test_the_image_is_found_in_every_documented_place(self):
        shapes = {
            "message.images": {"choices": [{"message": {"images": [{"type": "image_url", "image_url": {"url": self.URL}}]}}]},
            "images as strings": {"choices": [{"message": {"images": [self.URL]}}]},
            "images with a flat image_url": {"choices": [{"message": {"images": [{"image_url": self.URL}]}}]},
            "content parts": {"choices": [{"message": {"content": [{"type": "text", "text": "ok"}, {"type": "image_url", "image_url": {"url": self.URL}}]}}]},
            "output_image part": {"choices": [{"message": {"content": [{"type": "output_image", "image_url": self.URL}]}}]},
            "data url in text": {"choices": [{"message": {"content": "Вот: " + self.URL}}]},
            "images api data[]": {"data": [{"b64_json": base64.b64encode(REAL_PNG).decode()}]},
            "https url": {"choices": [{"message": {"images": [{"image_url": {"url": "https://cdn.example/x.png"}}]}}]},
        }
        for name, payload in shapes.items():
            ref = ap._image_ref(payload)
            self.assertTrue(ref.startswith(("data:image/", "https://")), name)
        self.assertEqual(ap.parse_image(shapes["message.images"]).data, REAL_PNG)

    def test_refusals_carry_the_provider_reason(self):
        cases = [
            {"error": {"message": "Content flagged by safety system", "code": 400}},
            {"choices": [{"error": {"message": "moderation_blocked"}, "message": {}}]},
            {"choices": [{"finish_reason": "content_filter", "message": {"content": "", "images": []}}]},
            {"choices": [{"finish_reason": "stop", "message": {"content": "", "refusal": "I can't help with that safety policy"}}]},
        ]
        for payload in cases:
            with self.assertRaises(AIError) as caught:
                ap._image_ref(payload)
            self.assertEqual(web_jobs.classify_error(caught.exception)[0], web_jobs.ERROR_SAFETY, payload)
        with self.assertRaises(AIError) as plain:
            ap._image_ref({"choices": [{"finish_reason": "stop", "message": {"content": "нет картинки"}}]})
        self.assertNotEqual(web_jobs.classify_error(plain.exception)[0], web_jobs.ERROR_SAFETY)  # a reply without a picture is not a moderation hit

    def test_http_errors_are_parsed_never_leak_and_reach_the_classifier(self):
        async def run(status, payload=None, text=None):
            return await ap._status_error(FakeResponse(status, payload, text), "GPTStudio не смог создать изображение. Попробуй позже.")
        import asyncio
        moderation = asyncio.run(run(400, {"error": {"message": "Request blocked by content moderation", "metadata": {"reasons": ["sexual"]}}}))
        self.assertEqual(web_jobs.classify_error(moderation)[0], web_jobs.ERROR_SAFETY)
        self.assertNotIn("moderation", str(moderation))  # the user text is the safe one
        self.assertIn("sexual", moderation.raw)
        badphoto = asyncio.run(run(400, {"error": {"message": "Invalid image: unsupported format"}}))
        self.assertEqual(web_jobs.classify_error(badphoto)[0], web_jobs.ERROR_REFERENCE)
        billing = asyncio.run(run(402, {"error": {"message": "Insufficient credits"}}))
        self.assertEqual(str(billing), "AI GPTStudio временно недоступен. Попробуй позже.")  # our key / balance problem, not the user's
        junk = asyncio.run(run(500, text="<html>gateway</html>"))
        self.assertEqual(junk.raw, "HTTP 500")

    def test_text_answers_in_parts_are_read(self):
        self.assertEqual(ap._message_text({"content": [{"type": "text", "text": "а"}, {"type": "text", "text": "б"}]}), "аб")
        self.assertEqual(ap._message_text({"content": "строка"}), "строка")
        self.assertEqual(ap._message_text({"content": None}), "")


# ------------------------------------------------------------------ fal.ai request / response audit
class FalAuditTests(unittest.TestCase):
    def test_every_reference_upload_is_compressed(self):
        big = heavy()
        endpoint, body = fal.image_request("blackforestlabs/flux-3.1/text-to-image", "кот", "1:1", [(big, "image/jpeg")] * 2)
        self.assertEqual(endpoint, "blackforestlabs/flux-3.1/edit-image")
        for uri in body["image_urls"]:
            self.assertLessEqual(max(decoded(uri).size), ap.REF_MAX_SIDE)
        self.assertLessEqual(max(decoded(fal.flux_request("кот", "1:1", [(big, "image/jpeg")])[1]["image_url"]).size), ap.REF_MAX_SIDE)
        self.assertLessEqual(max(decoded(fal.kling_request("волна", 5, (big, "image/jpeg"))[1]["image_url"]).size), ap.REF_MAX_SIDE)
        with self.assertRaises(AIError):
            fal.kling_request("волна", 5, (big, "image/gif"))

    def test_outputs_are_found_under_any_documented_key(self):
        url = {"url": "https://v3.fal.media/f.bin"}
        for key, payload in (("images", {"image": url}), ("images", {"images": [url]}), ("video", {"video": url}),
                             ("audio", {"audio_file": url}), ("audio", {"audio": url})):
            self.assertTrue(any(fal.file_url(payload, k) for k in fal.OUTPUT_KEYS[key]), (key, payload))
        self.assertFalse(any(fal.file_url({"images": [{"url": "http://insecure/x.png"}]}, k) for k in fal.OUTPUT_KEYS["images"]))

    def test_a_blanked_safety_checker_image_is_a_refusal(self):
        fal._check_nsfw({"images": [{"url": "https://x"}], "has_nsfw_concepts": [False]})
        fal._check_nsfw({"images": [{"url": "https://x"}]})
        with self.assertRaises(AIError) as caught:
            fal._check_nsfw({"images": [{"url": "https://x"}], "has_nsfw_concepts": [True]})
        self.assertEqual(web_jobs.classify_error(caught.exception)[0], web_jobs.ERROR_SAFETY)

    def test_submit_rejection_keeps_the_providers_reason(self):
        class Session:
            def post(self, *a, **k):
                response = FakeResponse(422, {"detail": [{"msg": "The content could not be processed because it violates content policy", "type": "content_policy_violation"}]})

                class Ctx:
                    async def __aenter__(self_inner):
                        return response

                    async def __aexit__(self_inner, *exc):
                        return False
                return Ctx()
        import asyncio
        with self.assertRaises(AIError) as caught:
            asyncio.run(fal._submit(Session(), "fal-ai/kling-video/v2.1/standard/image-to-video", {"prompt": "x"}))
        self.assertEqual(web_jobs.classify_error(caught.exception)[0], web_jobs.ERROR_SAFETY)
        self.assertIn("content_policy_violation", caught.exception.raw)
