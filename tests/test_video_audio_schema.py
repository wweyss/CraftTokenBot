import unittest

import ai_provider
import kie_client
import models_catalog as mc


class VideoAudioSchema(unittest.TestCase):
    def test_openrouter_field_is_generate_audio(self):
        for audio in (True, False):
            body = ai_provider.video_request_body("bytedance/seedance-2.5", "x", 5, "480p", audio=audio)
            self.assertIs(body["generate_audio"], audio)
            self.assertNotIn("audio", body)

    def test_native_aspect_ratio(self):
        b = ai_provider.video_request_body("bytedance/seedance-2.5", "x", 5, "480p", ratio="9:16")
        self.assertEqual(b["aspect_ratio"], "9:16")
        self.assertNotIn("9:16", b["prompt"])
        v = ai_provider.video_request_body("google/veo-3.1-fast", "x", 4, "720p", ratio="1:1")   # not listed: hint only
        self.assertNotIn("aspect_ratio", v)
        self.assertIn("1:1", v["prompt"])
        self.assertNotIn("aspect_ratio", ai_provider.video_request_body("bytedance/seedance-2.5", "x", 5, "480p"))

    def test_kie_fields(self):
        self.assertIs(kie_client.video_payload("wan/3-0-video", "x", 5, "480p", audio=False)["audio"], False)
        self.assertIs(kie_client.video_payload("pixverse-v7/text-to-video", "x", 5, "720p", audio=False)["generate_audio_switch"], False)

    def test_quality_tiers_priced_like_live_skus(self):
        import openrouter_pricing as op
        skus = {"seedance": {"video_tokens": "0.0000107", "video_tokens_1080p": "0.0000117"}, "wan": {"duration_seconds_480p": "0.05", "duration_seconds_720p": "0.1", "duration_seconds_1080p": "0.2"},
                "hailuo": {"duration_seconds_480p": "0.05", "duration_seconds_768p": "0.08"}}
        for spec in mc.ALL.values():
            grp = {"seedance": "seedance", "wan": "wan", "hailuo": "hailuo"}.get(spec.group)
            if spec.kind != "video" or not grp or spec.model == "wan/3-0-video":
                continue
            quote, _ = op.video_quote({"skus": skus[grp]}, spec.duration, spec.res_label, audio=spec.audio)
            self.assertLessEqual(abs(quote - spec.fallback_usd), spec.fallback_usd * 3 // 100 + 1, spec.key)   # within ~3% (cent rounding)

    def test_seedance_toggle(self):
        for key in ("seedance", "seedance_10", "seedance_flash"):
            spec = next(s for s in (*mc.VIDEO, *mc.VIDEO_LONG, *mc.VIDEO_WEB) if s.key == key)
            self.assertTrue(spec.audio and spec.audio_toggle, key)


class _Resp:
    def __init__(self, status, payload):
        self.status, self._p = status, payload
        self.content = self
    async def read(self, n=-1):
        import json
        return json.dumps(self._p).encode()
    async def json(self):
        return self._p
    async def __aenter__(self):
        return self
    async def __aexit__(self, *a):
        return False


class _Session:
    def __init__(self, replies):
        self.replies, self.bodies = list(replies), []
    def post(self, url, **kw):
        self.bodies.append(kw["json"].copy())
        return self.replies.pop(0)
    async def __aenter__(self):
        return self
    async def __aexit__(self, *a):
        return False


class RatioRetry(unittest.IsolatedAsyncioTestCase):
    async def _run(self, replies, model="bytedance/seedance-2.5"):
        import unittest.mock as um
        session = _Session(replies)
        frame = (b"\x89PNG" + b"0" * 50, "image/png")
        with um.patch.object(ai_provider, "client_session", lambda total: session), um.patch.object(ai_provider, "compress_reference", lambda d, m: (d, m)):
            with self.assertRaises(ai_provider.AIError):   # stops right after the POST: the reply has no polling url
                await ai_provider.generate_video(ai_provider.AIConfig(api_key="k"), "cat", model, 5, "480p", frame, ratio="9:16")
        return session.bodies

    async def test_retries_once_without_aspect_ratio_and_keeps_hint(self):
        bad = _Resp(422, {"error": {"message": "Invalid parameter: aspect_ratio is not supported"}})
        bodies = await self._run([bad, _Resp(200, {"id": "x"})])
        self.assertEqual(len(bodies), 2)
        self.assertEqual(bodies[0]["aspect_ratio"], "9:16")
        self.assertNotIn("aspect_ratio", bodies[1])
        self.assertIn("vertical 9:16 framing", bodies[1]["prompt"])

    async def test_unrelated_validation_error_is_not_retried(self):
        bodies = await self._run([_Resp(400, {"error": {"message": "duration out of range"}})])
        self.assertEqual(len(bodies), 1)

    async def test_second_ratio_error_is_not_retried_again(self):
        bad = {"error": {"message": "aspect_ratio invalid"}}
        bodies = await self._run([_Resp(400, bad), _Resp(400, bad)])
        self.assertEqual(len(bodies), 2)


if __name__ == "__main__":
    unittest.main()
