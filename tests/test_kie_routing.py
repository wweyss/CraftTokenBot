"""Kie.ai: Suno payload, SSRF guard, routing order, fallback without double work, hard polling deadline. No real HTTP."""
import asyncio
import os
import unittest
from unittest.mock import patch

import kie_client
import music_provider as mp
import provider_routing as pr
from ai_provider import AIError, TransientError, UnknownOutcome, public_https_url


class SsrfTests(unittest.TestCase):
    def test_public_https_url(self):
        for bad in ("http://tempfile.aiquickdraw.com/a.mp3", "https://127.0.0.1/a", "https://10.0.0.5/a", "https://[::1]/a", "https://localhost/a",
                    "https://user:pw@kie.ai/a", "https://kie.ai:8443/a", "https://intranet/a", "https://db.internal/a", "file:///etc/passwd", "", None, 5):
            self.assertFalse(public_https_url(bad), bad)
        self.assertTrue(public_https_url("https://v3.fal.media/files/a.png"))

    def test_kie_host_allowlist(self):
        self.assertTrue(kie_client.safe_media_url("https://tempfile.aiquickdraw.com/a.mp3"))
        self.assertTrue(kie_client.safe_media_url("https://cdn1.suno.ai/a.mp3"))
        for bad in ("https://evil.example/a.mp3", "https://kie.ai.evil.example/a", "https://notkie.ai/a", "https://169.254.169.254/latest"):
            self.assertFalse(kie_client.safe_media_url(bad), bad)
        with patch.dict(os.environ, {"KIE_MEDIA_HOSTS": "files.example.org"}):
            self.assertTrue(kie_client.safe_media_url("https://a.files.example.org/x"))

    def test_download_refuses_foreign_host_before_any_request(self):
        class Boom:
            def get(self, *a, **k):
                raise AssertionError("must not be called")
        with self.assertRaises(AIError):
            asyncio.run(kie_client.download(Boom(), "https://evil.example/a.mp3", "трек"))


class SunoPayloadTests(unittest.TestCase):
    def test_modes(self):
        with patch.dict(os.environ, {}, clear=True):
            custom = mp.suno_body("pop, female vocal", "строка 1\nстрока 2")
            self.assertEqual((custom["customMode"], custom["instrumental"], custom["style"], custom["prompt"]), (True, False, "pop, female vocal", "строка 1\nстрока 2"))
            self.assertTrue(custom["title"] and custom["callBackUrl"].startswith("https://"))
            auto = mp.suno_body("song about the sea", "")
            self.assertEqual((auto["customMode"], auto["instrumental"], auto["prompt"]), (False, False, "song about the sea"))
            self.assertNotIn("style", auto)
            inst = mp.suno_body("lo-fi instrumental beat", "")
            self.assertEqual((inst["customMode"], inst["instrumental"]), (True, True))
            self.assertEqual(len(mp.suno_body("x" * 900, "")["prompt"]), 500)
            self.assertEqual(auto["model"], "V5")
        with patch.dict(os.environ, {"SUNO_MODEL": "V4_5"}):
            self.assertEqual(mp.suno_body("a", "")["model"], "V4_5")

    def test_enabled_with_either_key_and_base_url(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(mp.suno_enabled())
            self.assertEqual(kie_client.base_url(), "https://api.kie.ai")
        for name in ("KIE_API_KEY", "SUNO_API_KEY"):
            with patch.dict(os.environ, {name: "k"}, clear=True):
                self.assertTrue(mp.suno_enabled())
        with patch.dict(os.environ, {"KIE_BASE_URL": "http://insecure.example"}, clear=True):
            self.assertEqual(kie_client.base_url(), "https://api.kie.ai")  # plain http is never accepted


class RoutingTests(unittest.TestCase):
    def setUp(self):
        pr._down.clear()

    def test_order_by_verified_cost_then_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pr.order("k", ["openrouter", "kie"], "openrouter"), ["openrouter", "kie"])
        with patch.dict(os.environ, {"PROVIDER_COSTS_JSON": '{"k": {"kie": 0.04, "openrouter": 0.06}}'}):
            self.assertEqual(pr.order("k", ["openrouter", "kie"], "openrouter"), ["kie", "openrouter"])
        with patch.dict(os.environ, {"PROVIDER_COSTS_JSON": "not json"}):
            self.assertEqual(pr.order("k", ["fal", "kie"], "fal"), ["fal", "kie"])

    def test_transient_failure_falls_back_once_and_cools_down(self):
        calls = []

        async def first():
            calls.append("kie")
            raise TransientError("429")

        async def second():
            calls.append("native")
            return "ok"
        res, who = asyncio.run(pr.run_chain("k", {"kie": first, "native": second}, "kie"))
        self.assertEqual((res, who, calls), ("ok", "native", ["kie", "native"]))  # each provider tried at most once
        self.assertTrue(pr.is_down("kie"))
        calls.clear()
        asyncio.run(pr.run_chain("k", {"kie": first, "native": second}, "kie"))
        self.assertEqual(calls, ["native"])  # the overloaded provider is skipped while cooling down

    def test_unknown_outcome_is_never_re_sent_elsewhere(self):
        calls = []

        async def first():
            calls.append("a")
            raise UnknownOutcome("maybe running")

        async def second():
            calls.append("b")
            return "x"
        with self.assertRaises(UnknownOutcome):
            asyncio.run(pr.run_chain("k", {"a": first, "b": second}, "a"))
        self.assertEqual(calls, ["a"])

    def test_all_fail_raises_last_error(self):
        async def bad():
            raise AIError("no")
        with self.assertRaises(AIError):
            asyncio.run(pr.run_chain("k", {"a": bad, "b": bad}, "a"))

    def test_media_route_needs_key_and_explicit_mapping(self):
        with patch.dict(os.environ, {"KIE_MEDIA_MODELS": '{"banana3": "google/nano-banana"}'}, clear=True):
            self.assertIsNone(kie_client.media_route("banana3"))  # no key -> off
        with patch.dict(os.environ, {"KIE_API_KEY": "k", "KIE_MEDIA_MODELS": '{"banana3": "google/nano-banana", "x": "bad id!"}'}, clear=True):
            self.assertEqual(kie_client.media_route("banana3"), "google/nano-banana")
            self.assertIsNone(kie_client.media_route("x"))
            self.assertIsNone(kie_client.media_route("veo31"))


class MusicFallbackTests(unittest.TestCase):
    def setUp(self):
        pr._down.clear()
        self.env = patch.dict(os.environ, {"KIE_API_KEY": "k", "FAL_KEY": "f"}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def run_music(self, suno, minimax, ace=None, **kw):
        calls = []

        async def wrap(name, fn, *a, **k):
            calls.append((name, sorted(k)))
            return await fn()
        with patch.object(mp, "_generate_suno", lambda *a, **k: wrap("suno", suno, *a, **k)), \
                patch.object(mp, "_generate_minimax", lambda *a, **k: wrap("minimax", minimax, *a, **k)), \
                patch.object(mp, "_generate_ace", lambda *a, **k: wrap("ace", ace or minimax, *a, **k)):
            try:
                return asyncio.run(mp.generate_music("pop", "", "suno", **kw)), calls
            except AIError as exc:
                return exc, calls

    def test_suno_falls_back_to_minimax_with_fresh_job_and_no_resume(self):
        async def suno():
            raise TransientError("429")

        async def minimax():
            return mp.MusicResult(b"mp3")
        res, calls = self.run_music(suno, minimax, on_request=lambda r: None, resume="oldtask123")
        self.assertEqual(res.data, b"mp3")
        self.assertEqual([c[0] for c in calls], ["suno", "minimax"])
        self.assertEqual(calls[0][1], ["on_request", "resume"])
        self.assertEqual(calls[1][1], [])  # Suno's task id / resume handle never reach the backup provider

    def test_chain_reaches_ace_and_unknown_outcome_does_not_fall_back(self):
        async def failing():
            raise AIError("x")

        async def ace():
            return mp.MusicResult(b"ace")
        calls = []
        res, calls = self.run_music(failing, failing, ace)
        self.assertEqual([c[0] for c in calls], ["suno", "minimax", "ace"])

        async def unknown():
            raise UnknownOutcome("maybe")
        res, calls = self.run_music(unknown, ace)
        self.assertIsInstance(res, UnknownOutcome)
        self.assertEqual([c[0] for c in calls], ["suno"])  # the paid Suno task may still run: no second paid job

    def test_without_fal_key_suno_failure_is_returned(self):
        async def suno():
            raise TransientError("429")
        with patch.dict(os.environ, {"KIE_API_KEY": "k"}, clear=True):
            res, calls = self.run_music(suno, suno)
        self.assertIsInstance(res, TransientError)
        self.assertEqual([c[0] for c in calls], ["suno"])


class PollingDeadlineTests(unittest.TestCase):
    def test_suno_poll_deadline_is_a_refundable_error(self):
        async def pending(*a, **k):
            return {"status": "PENDING"}
        with patch.object(kie_client, "_json_request", pending):
            with self.assertRaises(AIError) as cm:
                asyncio.run(mp._suno_poll(None, "task1234", 0.0, interval=0))
        self.assertNotIsInstance(cm.exception, UnknownOutcome)  # plain AIError -> Reserve is refunded by the caller

    def test_suno_poll_failed_status_and_success(self):
        async def failed(*a, **k):
            return {"status": "GENERATE_AUDIO_FAILED"}
        with patch.object(kie_client, "_json_request", failed), self.assertRaises(AIError):
            asyncio.run(mp._suno_poll(None, "task1234", 5, interval=0))

        async def ok(*a, **k):
            return {"status": "SUCCESS", "response": {"sunoData": [{"audioUrl": "https://musicfile.kie.ai/a.mp3", "imageUrl": "https://musicfile.kie.ai/a.jpg"}]}}
        with patch.object(kie_client, "_json_request", ok):
            track = asyncio.run(mp._suno_poll(None, "task1234", 5, interval=0))
        self.assertEqual(track["audioUrl"], "https://musicfile.kie.ai/a.mp3")

    def test_media_task_deadline_and_fail(self):
        async def pending(*a, **k):
            return {"state": "generating"}
        with patch.object(kie_client, "_json_request", pending), self.assertRaises(AIError) as cm:
            asyncio.run(kie_client.wait_task(None, "task1234", deadline=0, interval=0))
        self.assertNotIsInstance(cm.exception, UnknownOutcome)

        async def done(*a, **k):
            return {"state": "success", "resultJson": '{"resultUrls": ["https://tempfile.aiquickdraw.com/a.png"]}'}
        with patch.object(kie_client, "_json_request", done):
            self.assertEqual(asyncio.run(kie_client.wait_task(None, "task1234", 5, 0)), ["https://tempfile.aiquickdraw.com/a.png"])


class WebBackendRoutingTests(unittest.TestCase):
    """Fallback inside WebBackend: the provider chain is one backend call, so the job is reserved / captured once."""
    def setUp(self):
        pr._down.clear()

    def test_image_kie_failure_uses_native_once_and_refs_skip_kie(self):
        import main
        backend = main.WebBackend()
        native_calls, kie_calls = [], []

        async def native(model, prompt, ratio, refs=None):
            native_calls.append(refs)
            return "native-image"

        async def kie(slot, payload, label, **kw):
            kie_calls.append(slot)
            raise TransientError("429")
        env = {"KIE_API_KEY": "k", "KIE_MEDIA_MODELS": '{"banana3": "google/nano-banana"}', "PROVIDER_COSTS_JSON": '{"image:banana3": {"kie": 0.01, "openrouter": 0.09}}'}
        model = main.mc.ALL["banana3"].model
        with patch.dict(os.environ, env), patch.object(backend, "_image_native", native), patch.object(main.kie_client, "run_media", kie):
            self.assertEqual(asyncio.run(backend.image(model, "cat", "1:1")), "native-image")
            self.assertEqual((kie_calls, len(native_calls)), (["banana3"], 1))  # Kie was cheaper -> first; one native fallback
            asyncio.run(backend.image(model, "cat", "1:1", refs=[b"x"]))
            self.assertEqual(kie_calls, ["banana3"])  # references stay with the native provider
        with patch.dict(os.environ, {}, clear=True), patch.object(backend, "_image_native", native), patch.object(main.kie_client, "run_media", kie):
            asyncio.run(backend.image(model, "cat", "1:1"))
            self.assertEqual(kie_calls, ["banana3"])  # no Kie key: never routed


if __name__ == "__main__":
    unittest.main()
