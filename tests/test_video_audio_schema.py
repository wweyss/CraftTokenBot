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

    def test_kie_fields(self):
        self.assertIs(kie_client.video_payload("wan/3-0-video", "x", 5, "480p", audio=False)["audio"], False)
        self.assertIs(kie_client.video_payload("pixverse-v7/text-to-video", "x", 5, "720p", audio=False)["generate_audio_switch"], False)

    def test_seedance_toggle(self):
        for key in ("seedance", "seedance_10", "seedance_flash"):
            spec = next(s for s in (*mc.VIDEO, *mc.VIDEO_LONG, *mc.VIDEO_WEB) if s.key == key)
            self.assertTrue(spec.audio and spec.audio_toggle, key)


if __name__ == "__main__":
    unittest.main()
