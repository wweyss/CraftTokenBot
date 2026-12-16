"""fal.ai payload audit: reference field names, endpoint switching text->image, ratios / durations, fal.storage upload and its fallback. No network."""
import base64
import unittest
from types import SimpleNamespace
from unittest import mock

import fal_client as fc
import models_catalog as mc
from ai_provider import AIError

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
REF = [(PNG, "image/png")]


class Payloads(unittest.TestCase):
    def test_every_fal_image_model_switches_endpoint_and_uses_image_urls(self):
        self.assertGreaterEqual(len(fc.IMAGE_ENDPOINTS), 4)
        for ep in fc.IMAGE_ENDPOINTS:
            e0, b0 = fc.image_request(ep, "кот", "1:1")
            e1, b1 = fc.image_request(ep, "кот", "1:1", REF)
            self.assertEqual(e0, ep)
            self.assertEqual(e1, fc.IMAGE_ENDPOINTS[ep][0])
            self.assertNotIn("image_urls", b0)
            self.assertTrue(b1["image_urls"][0].startswith("data:image/png;base64,"))

    def test_image_ratios_per_family(self):
        _, b = fc.image_request("blackforestlabs/flux-3.1/text-to-image", "x", "16:9")
        self.assertEqual(b["aspect_ratio"], "16:9")
        _, b = fc.image_request("bytedance/seedream/v5.5/text-to-image", "x", "9:16")
        self.assertEqual(b["image_size"], {"width": 936, "height": 1664})
        _, b = fc.image_request("fal-ai/kling-image/o3/text-to-image", "x", "4:5")
        self.assertEqual(b["aspect_ratio"], "3:4")
        _, b = fc.image_request("fal-ai/kling-image/o3/text-to-image", "x", "1:1", REF)
        self.assertEqual(b["aspect_ratio"], "1:1")

    def test_flux_dev_uses_single_image_url(self):
        self.assertEqual(fc.flux_request("x")[0], fc.FLUX_DEV)
        ep, b = fc.flux_request("x", "1:1", REF)
        self.assertEqual(ep, fc.FLUX_DEV_I2I)
        self.assertIn("image_url", b)
        self.assertNotIn("image_urls", b)

    def test_kling_video_fields(self):
        ep, b = fc.kling_request("x", 5)
        self.assertTrue(ep.endswith("text-to-video") and b["duration"] == "5" and b["aspect_ratio"] == "16:9" and "image_url" not in b)
        ep, b = fc.kling_request("x", 10, REF[0])
        self.assertTrue(ep.endswith("image-to-video") and b["duration"] == "10" and b["image_url"].startswith("data:"))
        with self.assertRaises(AIError):
            fc.kling_request("x", 7)

    def test_kling4_video_fields(self):
        ep, b = fc.kling4_request("x", 5, "720p")
        self.assertEqual((ep, b["duration"], b["aspect_ratio"]), (fc.KLING4_T2V, 5, "16:9"))
        ep, b = fc.kling4_request("x", 12, "720p", REF[0])
        self.assertEqual(ep, fc.KLING4_I2V)
        self.assertIn("start_image_url", b)
        self.assertNotIn("aspect_ratio", b)
        for bad in (2, 31, True):
            with self.assertRaises(AIError):
                fc.kling4_request("x", bad)

    def test_catalog_fal_video_models_have_known_durations(self):
        for spec in mc.CATALOG:
            if spec.provider == "fal" and spec.kind == "video" and spec.duration:
                self.assertTrue(3 <= spec.duration <= 30, spec.key)


class FakeResp:
    def __init__(self, status=200, body=None):
        self.status, self._b = status, body or {}

    async def json(self):
        return self._b

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    def __init__(self, init=None, put=None):
        self.calls, self.init, self.put_resp = [], init or FakeResp(200, {"upload_url": "https://v3.fal.media/up/1", "file_url": "https://v3.fal.media/files/a.png"}), put or FakeResp(200)

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw.get("json")))
        return self.init

    def put(self, url, **kw):
        self.calls.append(("PUT", url, len(kw.get("data") or b"")))
        return self.put_resp

    async def close(self):
        pass


class Upload(unittest.IsolatedAsyncioTestCase):
    async def test_upload_flow_returns_clean_https_url(self):
        s = FakeSession()
        uri = "data:image/png;base64," + base64.b64encode(PNG).decode()
        url = await fc.upload_to_fal_storage(uri, "k", session=s)
        self.assertEqual(url, "https://v3.fal.media/files/a.png")
        self.assertEqual([c[0] for c in s.calls], ["POST", "PUT"])
        self.assertEqual(s.calls[0][1], fc.STORAGE_INITIATE)
        self.assertEqual(s.calls[0][2]["content_type"], "image/png")

    async def test_foreign_host_and_failures_are_refused(self):
        bad = FakeSession(init=FakeResp(200, {"upload_url": "https://evil.example/u", "file_url": "https://v3.fal.media/f.png"}))
        with self.assertRaises(AIError):
            await fc.upload_to_fal_storage(PNG, "k", session=bad)
        with self.assertRaises(AIError):
            await fc.upload_to_fal_storage(PNG, "k", session=FakeSession(init=FakeResp(500)))
        with self.assertRaises(AIError):
            await fc.upload_to_fal_storage("data:text/plain;base64,AAAA", "k", session=FakeSession())

    async def test_references_are_externalized_with_fallback(self):
        _, body = fc.image_request("bytedance/seedream/v5.5/text-to-image", "x", "1:1", REF * 2)
        with mock.patch.object(fc, "api_key", return_value="k"):
            out = await fc.externalize_references(body, FakeSession())
        self.assertEqual(out["image_urls"], ["https://v3.fal.media/files/a.png"] * 2)
        self.assertTrue(body["image_urls"][0].startswith("data:"))  # the input is not mutated
        with mock.patch.object(fc, "api_key", return_value="k"):
            down = await fc.externalize_references(body, FakeSession(init=FakeResp(503)))
        self.assertEqual(down["image_urls"], body["image_urls"])  # storage down -> data URIs, the job still runs
        _, k4 = fc.kling4_request("x", 5, "720p", REF[0])
        with mock.patch.object(fc, "api_key", return_value="k"):
            self.assertTrue((await fc.externalize_references(k4, FakeSession()))["start_image_url"].startswith("https://"))
        text_only = {"prompt": "x"}
        self.assertIs(await fc.externalize_references(text_only, None), text_only)


if __name__ == "__main__":
    unittest.main()
