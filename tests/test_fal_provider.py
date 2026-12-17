"""fal.ai provider: Queue API client (mocked HTTP, no real calls), MiniMax / Suno music and Kling video jobs, refunds on failure."""
import asyncio
import os
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock, patch

import fal_client
import models_catalog as mc
import music_provider
from ai_provider import AIError, UnknownOutcome
from test_sprint6_jobs import JobCase, MP4, Backend

KEY = "test-fal-key"
MP3 = b"ID3" + b"a" * 64
Q = "https://queue.fal.run"


class Resp:
    def __init__(self, status=200, body=None, data=b""):
        self.status, self._body, self._data = status, body, data
        self.content = SimpleNamespace(iter_chunked=self._chunks)

    async def _chunks(self, n):
        for i in range(0, len(self._data), n):
            yield self._data[i:i + n]

    async def json(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    """Scripted queue.fal.run: routes by (method, url); a list of responses is consumed one per call, the last repeats."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def _go(self, method, url, kw):
        self.calls.append((method, url, kw))
        r = self.routes[(method, url)]
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        return r

    def post(self, url, **kw):
        return self._go("POST", url, kw)

    def get(self, url, **kw):
        return self._go("GET", url, kw)


def job_routes(endpoint="fal-ai/minimax-music", app="fal-ai/minimax-music", statuses=("COMPLETED",), result=None, submit=None, file=MP3, key="audio"):
    rid = "req-12345678"
    base = f"{Q}/{app}/requests/{rid}"
    return {
        ("POST", f"{Q}/{endpoint}"): submit or Resp(200, {"request_id": rid, "status_url": base + "/status", "response_url": base}),
        ("GET", base + "/status"): [Resp(200, {"status": s}) for s in statuses],
        ("GET", base): Resp(200, result or {key: {"url": "https://v3.fal.media/files/out"}}),
        ("GET", "https://v3.fal.media/files/out"): Resp(200, data=file),
    }


def patched(session):
    return patch.object(fal_client, "_session", lambda total: session)


ENV = {"FAL_KEY": KEY, "HTTPS_PROXY": "http://xray-client:1081"}


class QueueClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV)
        self.env.start()
        self.addCleanup(self.env.stop)

    async def test_music_submit_poll_result_download_with_key_and_proxy(self):
        s = FakeSession(job_routes(statuses=("IN_QUEUE", "IN_PROGRESS", "COMPLETED")))
        with patched(s):
            data, payload = await fal_client.run("fal-ai/minimax-music", {"tags": "pop"}, "audio", "аудио", interval=0)
        self.assertEqual(data, MP3)
        methods = [(m, u.rsplit("/", 1)[-1]) for m, u, _ in s.calls]
        self.assertEqual(methods, [("POST", "minimax-music"), ("GET", "status"), ("GET", "status"), ("GET", "status"),
                                   ("GET", "req-12345678"), ("GET", "out")])
        submit = s.calls[0][2]
        self.assertEqual(submit["headers"], {"Authorization": f"Key {KEY}"})
        self.assertEqual(submit["json"], {"tags": "pop"})
        self.assertEqual(submit["proxy"], "http://xray-client:1081")
        self.assertTrue(all(kw["proxy"] == "http://xray-client:1081" for _, _, kw in s.calls))
        self.assertNotIn("headers", s.calls[-1][2])  # the key is never sent to the CDN

    async def test_without_key_everything_is_unavailable_and_nothing_is_sent(self):
        with patch.dict(os.environ, {"FAL_KEY": ""}), patched(FakeSession({})) as _:
            with self.assertRaises(fal_client.FalUnavailable):
                await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио")
            self.assertFalse(music_provider.enabled())
            self.assertFalse((await mc.quote(mc.ALL["suno"], catalog={}, cbr=Decimal(90), media={})).available)
            q = await mc.quote(mc.ALL["kling_5"], catalog={}, cbr=Decimal(90), media={})
            self.assertFalse(q.available)
            self.assertFalse((await mc.quote(mc.ALL["minimax_music"], catalog={}, cbr=Decimal(90), media={})).available)

    async def test_kling_uses_app_level_status_and_result_urls_when_not_returned(self):
        ep = "fal-ai/kling-video/v2.1/standard/image-to-video"
        routes = job_routes(endpoint=ep, app="fal-ai/kling-video", result={"video": {"url": "https://v3.fal.media/files/out"}},
                            submit=Resp(200, {"request_id": "req-12345678"}), file=MP4, key="video")
        s = FakeSession(routes)
        with patched(s):
            data, _ = await fal_client.run(ep, {"prompt": "x"}, "video", "видео", interval=0)
        self.assertEqual(data, MP4)
        self.assertEqual(s.calls[1][1], f"{Q}/fal-ai/kling-video/requests/req-12345678/status")

    async def test_foreign_status_url_is_ignored(self):
        rid, base = "req-12345678", f"{Q}/fal-ai/minimax-music/requests/req-12345678"
        routes = job_routes(submit=Resp(200, {"request_id": rid, "status_url": "https://evil.example/s", "response_url": "http://queue.fal.run/x"}))
        s = FakeSession(routes)
        with patched(s):
            await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)
        self.assertTrue(all("evil.example" not in u for _, u, _ in s.calls))
        self.assertEqual(s.calls[1][1], base + "/status")

    async def test_status_http_202_keeps_polling_until_200(self):
        routes = job_routes()
        st = ("GET", f"{Q}/fal-ai/minimax-music/requests/req-12345678/status")
        routes[st] = [Resp(202), Resp(202, {"status": "IN_QUEUE"}), Resp(200, {"status": "COMPLETED"})]
        s = FakeSession(routes)
        with patched(s):
            data, _ = await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)
        self.assertEqual(data, MP3)
        self.assertEqual(sum(u.endswith("/status") for _, u, _ in s.calls), 3)

    async def test_status_other_http_codes_still_fail(self):
        routes = job_routes()
        routes[("GET", f"{Q}/fal-ai/minimax-music/requests/req-12345678/status")] = Resp(404)
        with patched(FakeSession(routes)):
            with self.assertRaises(AIError):
                await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)

    async def test_failed_status_raises_ai_error(self):
        for status in ("FAILED", "ERROR"):
            with patched(FakeSession(job_routes(statuses=("IN_PROGRESS", status)))):
                with self.assertRaises(AIError):
                    await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)

    async def test_completed_with_error_payload_raises(self):
        routes = job_routes()
        routes[("GET", f"{Q}/fal-ai/minimax-music/requests/req-12345678/status")] = Resp(200, {"status": "COMPLETED", "error": "boom"})
        with patched(FakeSession(routes)):
            with self.assertRaises(AIError):
                await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)

    async def test_poll_deadline_raises_instead_of_hanging(self):
        with patched(FakeSession(job_routes(statuses=("IN_PROGRESS",)))):
            with self.assertRaises(UnknownOutcome):  # a live job past the deadline is never refunded blindly: manual review
                await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", deadline=0.0, interval=0)

    async def test_overloaded_submit_is_retried_then_succeeds(self):
        routes = job_routes()
        good = routes[("POST", f"{Q}/fal-ai/minimax-music")]
        routes[("POST", f"{Q}/fal-ai/minimax-music")] = [Resp(503), Resp(429), good]
        s = FakeSession(routes)
        with patched(s), patch("ai_provider.asyncio.sleep", AsyncMock()):
            data, _ = await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)
        self.assertEqual(data, MP3)
        self.assertEqual(sum(m == "POST" for m, _, _ in s.calls), 3)

    async def test_persistent_overload_and_bad_results_fail_safely(self):
        routes = job_routes()
        routes[("POST", f"{Q}/fal-ai/minimax-music")] = Resp(503)
        with patched(FakeSession(routes)), patch("ai_provider.asyncio.sleep", AsyncMock()):
            with self.assertRaises(AIError):
                await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)
        for result in ({"x": 1}, {"audio": {"url": "http://insecure/x"}}, {"audio": {}}):
            with patched(FakeSession(job_routes(result=result))):
                with self.assertRaises(AIError):
                    await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)
        with patched(FakeSession(job_routes(file=b""))):
            with self.assertRaises(AIError):
                await fal_client.run("fal-ai/minimax-music", {}, "audio", "аудио", interval=0)

    async def test_endpoint_is_validated(self):
        with self.assertRaises(AIError):
            await fal_client.run("../evil", {}, "audio", "аудио")


class RequestBodyTests(unittest.TestCase):
    def test_music_bodies(self):
        model, custom, body = music_provider.music_request_body("minimax_music", "pop, female vocal, upbeat", "[verse] la la la la")
        self.assertEqual((model, custom), ("minimax_music", True))
        self.assertEqual(body, {"prompt": "[verse] la la la la", "lyrics_prompt": "pop, female vocal, upbeat"})
        _, _, inst = music_provider.music_request_body("minimax_music", "lo-fi chill beats", "")
        self.assertIn("[inst]", inst["prompt"])
        _, custom, suno = music_provider.music_request_body("suno", "pop", "строка 1\nстрока 2")
        self.assertTrue(custom)
        self.assertEqual((suno["customMode"], suno["instrumental"], suno["style"], suno["prompt"]), (True, False, "pop", "строка 1\nстрока 2"))
        _, custom, auto = music_provider.music_request_body("suno", "pop ballad about the sea", "")
        self.assertFalse(custom)
        self.assertEqual((auto["customMode"], auto["prompt"]), (False, "pop ballad about the sea"))
        for bad in (("x", "a", ""), ("suno", "", ""), ("suno", "a" * 1001, ""), ("minimax_music", "x", "l" * 601), ("suno", "x", "l" * 3001)):
            with self.assertRaises(AIError, msg=bad):
                music_provider.music_request_body(*bad)

    def test_kling_text_and_image_to_video(self):
        ep, body = fal_client.kling_request("волна", 5)
        self.assertEqual(ep, "fal-ai/kling-video/v2.1/standard/text-to-video")
        self.assertEqual((body["duration"], body["prompt"]), ("5", "волна"))
        ep, body = fal_client.kling_request("волна", 10, (b"\x89PNG", "image/png"))
        self.assertEqual(ep, "fal-ai/kling-video/v2.1/standard/image-to-video")
        self.assertTrue(body["image_url"].startswith("data:image/png;base64,"))
        for bad in (("", 5), ("x", 7), ("x" * 4001, 5)):
            with self.assertRaises(AIError):
                fal_client.kling_request(*bad)

    def test_catalog_entries(self):
        suno, mm, k5, k10 = (mc.ALL[k] for k in ("suno", "minimax_music", "kling_5", "kling_10"))
        self.assertEqual((suno.title, suno.provider, mm.title, mm.provider, mm.model), ("Suno", "suno", "MiniMax Music", "fal", "fal-ai/minimax-music/v1.5"))
        self.assertNotIn("ace_30", mc.ALL)
        self.assertEqual((k5.title, k5.duration, k10.duration, k5.provider), ("Kling 2.1", 5, 10, "fal"))
        self.assertTrue(all(s.web_only for s in (suno, mm, k5, k10)))
        self.assertNotIn("kling_5", mc.static_meta())  # not offered in the Telegram Mini App
        self.assertTrue(mc.is_fal_model(k5.model) and not mc.is_fal_model("alibaba/happywan"))


class FalBackend(Backend):
    async def music(self, prompt, lyrics, duration=None, model=None):
        self.music_args = (prompt, lyrics, model)
        return await self._out()

    async def video(self, model, prompt, duration, resolution, first_frame=None):
        self.video_args = (model, prompt, duration, resolution, first_frame)
        return await self._out()


class FalJobTests(JobCase):
    async def asyncSetUp(self):
        self.env = patch.dict(os.environ, ENV)
        self.env.start()
        await super().asyncSetUp()
        self.backend = self.jobs.backend = FalBackend()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.env.stop()

    async def test_music_job_captures_and_stores_mp3(self):
        self.backend.data = MP3
        r = await self.post(self.form(model="minimax_music", prompt="lo-fi", lyrics="la la"))
        self.assertEqual(r.status, 202)
        gid = (await r.json())["generation_id"]
        await self.settle()
        self.assertEqual(self.backend.music_args, ("lo-fi", "la la", "minimax_music"))
        self.assertEqual(self.db.wallet["paid"], 93)
        dl = await self.client.get(f"/api/miniapp/history/{gid}/download?i=0&preview=1")
        self.assertEqual((dl.status, dl.headers["Content-Type"], await dl.read()), (200, "audio/mpeg", MP3))

    async def test_suno_job_is_routed_to_suno_with_lyrics_and_no_duration(self):
        with patch.dict(os.environ, {"SUNO_API_KEY": "s"}):
            r = await self.post(self.form(model="suno", prompt="ambient"))
        self.assertEqual(r.status, 202)
        await self.settle()
        self.assertEqual(self.backend.music_args, ("ambient", "", "suno"))

    async def test_provider_error_and_timeout_release_the_reservation(self):
        self.backend.error = AIError("fal failed")  # a definite provider error: released at once
        gid = (await (await self.post(self.form(model="minimax_music", prompt="x"))).json())["generation_id"]
        await self.settle()
        self.assertEqual(self.db.wallet["paid"], 100)
        self.assertEqual((self.db.by_id[gid]["status"], self.db.by_id[gid]["refunded"]), ("failed", True))

    async def test_timeout_after_the_request_was_sent_is_reconciled_not_refunded_blindly(self):
        self.backend.error = asyncio.TimeoutError()
        before = self.db.wallet["paid"]
        gid = (await (await self.post(self.form(model="minimax_music", prompt="x"))).json())["generation_id"]
        await self.settle()
        row = self.db.by_id[gid]
        self.assertEqual((row["status"], row["refunded"]), ("reconciliation", False))
        self.assertLess(self.db.wallet["paid"], before)  # still reserved: the provider may have accepted and charged

    async def test_kling_job_passes_duration_and_start_frame(self):
        from test_sprint6_jobs import REAL_PNG
        self.backend.data = MP4
        fd = self.form(model="kling_10", prompt="волна")
        fd.add_field("images[]", REAL_PNG, filename="f.png", content_type="image/png")
        r = await self.post(fd)
        self.assertEqual(r.status, 202)
        await self.settle()
        model, prompt, duration, _, frame = self.backend.video_args
        self.assertEqual((model, prompt, duration), (mc.ALL["kling_10"].model, "волна", 10))
        self.assertIsNotNone(frame)
        self.assertEqual(self.db.wallet["paid"], 93)

    async def test_kling_failure_refunds(self):
        self.backend.error = AIError("fal failed")
        await self.post(self.form(model="kling_5", prompt="x"))
        await self.settle()
        self.assertEqual(self.db.wallet["paid"], 100)

    async def test_without_fal_key_503_with_russian_text_and_no_reservation(self):
        with patch.dict(os.environ, {"FAL_KEY": ""}):
            for model in ("minimax_music", "kling_5"):
                r = await self.post(self.form(model=model, prompt="x"))
                self.assertEqual(r.status, 503)
                self.assertIn("fal.ai", (await r.json())["error"])
        self.assertEqual((self.db.wallet["paid"], self.db.ledger, self.backend.calls), (100, [], 0))

    async def test_music_form_limits_and_lyrics_only_for_music(self):
        self.assertEqual((await self.post(self.form(model="minimax_music", prompt="x" * 1001))).status, 400)
        self.assertEqual((await self.post(self.form(model="minimax_music", prompt="x", lyrics="l" * 601))).status, 400)  # MiniMax lyrics cap
        self.assertEqual((await self.post(self.form(model="suno", prompt="x", lyrics="l" * 3001))).status, 400)
        self.assertEqual((await self.post(self.form(model="flux", prompt="x", lyrics="la"))).status, 400)
        self.assertEqual((self.db.wallet["paid"], self.backend.calls), (100, 0))


if __name__ == "__main__":
    unittest.main()


class Kling4AndGrokImagine(unittest.IsolatedAsyncioTestCase):
    def test_kling4_text_and_image_to_video_follow_the_fal_schema(self):
        ep, body = fal_client.kling4_request("волна", 5)
        self.assertEqual(ep, "kling/v4/text-to-video")
        self.assertEqual(body, {"prompt": "волна", "duration": 5, "resolution": "720p", "aspect_ratio": "16:9"})
        ep, body = fal_client.kling4_request("волна", 10, "720p", (b"\x89PNG", "image/png"))
        self.assertEqual(ep, "kling/v4/image-to-video")
        self.assertTrue(body["start_image_url"].startswith("data:image/png;base64,"))
        self.assertEqual(body["duration"], 10)
        self.assertNotIn("image_url", body)
        self.assertNotIn("aspect_ratio", body)
        for bad in (("", 5), ("x", 2), ("x", 31), ("x", "5"), ("x", True), ("x", 5, "8k"), ("x", 5, "720p", (b"x", "image/gif"))):
            with self.assertRaises(AIError):
                fal_client.kling4_request(*bad)

    def test_kling4_and_grok_catalog_entries(self):
        self.assertTrue(fal_client.is_kling4("kling/v4/text-to-video"))
        self.assertFalse(fal_client.is_kling4("fal-ai/kling-video/v2.1/standard"))
        for key, usd in (("kling4_5", "0.785"), ("kling4_10", "1.57")):
            spec = mc.ALL[key]
            self.assertEqual((spec.provider, spec.fallback_usd, spec.resolution, spec.audio), ("fal", Decimal(usd), "720p", False))
            self.assertEqual(spec.fallback_usd, Decimal("0.157") * spec.duration)
        v15, lite = mc.ALL["grok_video15"], mc.ALL["grok_video_lite"]
        self.assertEqual((v15.model, v15.fallback_usd), ("x-ai/grok-imagine-video-1.5", Decimal("0.14") * 5))
        self.assertEqual((lite.model, lite.fallback_usd), ("x-ai/grok-imagine-video-1.5-lite", Decimal("0.03") * 5))
        img = mc.ALL["grok_image"]
        self.assertEqual((img.model, img.fallback_usd, img.ref_input_usd, mc.ref_limit(img)), ("x-ai/grok-imagine-image-2.0", Decimal("0.06"), Decimal("0.01"), 4))
        self.assertEqual([mc.ref_limit(mc.ALL[k]) for k in ("kling4_5", "grok_video15", "grok_video_lite")], [1, 1, 1])

    async def test_prices_use_the_single_formula_and_live_price_never_lowers_the_floor(self):
        import pricing
        media = {"x-ai/grok-imagine-image-2.0": {"kind": "image", "usd5": None}}
        q = await mc.quote(mc.ALL["grok_image"], catalog={"x-ai/grok-imagine-image-2.0": {"image": "0.01"}}, cbr=Decimal(90), media=media)
        self.assertEqual(q.credits, pricing.fixed_price(Decimal("0.06"), Decimal(90), "image"))
        q3 = await mc.quote(mc.ALL["grok_image"], catalog={}, cbr=Decimal(90), media=media, refs=3)
        self.assertEqual(q3.credits, pricing.fixed_price(Decimal("0.09"), Decimal(90), "image"))
        with mock.patch.dict("os.environ", {"FAL_KEY": "k"}):
            k = await mc.quote(mc.ALL["kling4_5"], catalog={}, cbr=Decimal(90), media={})
        self.assertEqual((k.available, k.credits), (True, pricing.fixed_price(Decimal("0.785"), Decimal(90), "video")))

    async def test_video_for_routes_kling4_to_its_own_endpoint(self):
        import main
        seen = []

        async def fake(prompt, duration, resolution, first_frame=None, **kw):
            seen.append((prompt, duration, resolution, first_frame, kw))
            return "ok"
        with mock.patch.object(fal_client, "generate_kling4", fake):
            self.assertEqual(await main.video_for("kling/v4/text-to-video", "p", 10, "720p", audio=True), "ok")
        self.assertEqual(seen[0][:3], ("p", 10, "720p"))
        self.assertNotIn("audio", seen[0][4])
