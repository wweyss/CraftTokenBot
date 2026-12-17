"""Preset voices: unique ids, a female / male split with narrators, and every id is accepted by the TTS request builder."""
import unittest

import fal_client
import models_catalog as mc


class VoicePresetTests(unittest.TestCase):
    def test_sixteen_unique_voices_with_labels(self):
        ids = [v[0] for v in mc.VOICES]
        self.assertEqual(len(ids), 16)
        self.assertEqual(len(set(ids)), 16)
        for key, name, gender, hint in mc.VOICES:
            self.assertTrue(key.isalpha() and name and hint, key)
            self.assertIn(gender, ("female", "male"))
        for new in ("Rachel", "Charlie", "Callum", "Liam", "Charlotte", "Matilda", "Will", "Eric"):
            self.assertIn(new, mc.VOICE_KEYS)
        self.assertEqual(sum(v[2] == "female" for v in mc.VOICES), 7)
        self.assertGreaterEqual(sum("рассказчик" in v[3] or "диктор" in v[3] for v in mc.VOICES), 4)   # narrators among both genders
        self.assertIn(mc.DEFAULT_VOICE, mc.VOICE_KEYS)

    def test_every_voice_builds_a_tts_request_and_unknown_is_refused(self):
        for key in mc.VOICE_KEYS:
            self.assertEqual(fal_client.tts_request("Привет", key)[1]["voice"], key)
        with self.assertRaises(fal_client.AIError):
            fal_client.tts_request("Привет", "Nobody")

    def test_preview_script_covers_the_whole_list(self):
        src = open("scripts/generate_voice_previews.py", encoding="utf-8").read()
        self.assertIn("mc.VOICE_KEYS", src)   # no hand-kept list: new voices are rendered automatically


if __name__ == "__main__":
    unittest.main()
