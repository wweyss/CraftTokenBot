"""«Референс стиля» трендов: при 2+ входных фото выбор явный, чужие фото не публикуются (без сети, без платных вызовов)."""
import os
import unittest

from database import Database
from test_trends_share import FILE_KEY, GID, ORIGIN, TrendCase

KEYS = ["ab/" + str(n) * 8 + "-1111-4111-8111-" + str(n) * 12 + ".webp" for n in (3, 4)]


class StyleRefTests(TrendCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for n, key in enumerate(KEYS):
            with open(os.path.join(self.tmp.name, key), "wb") as handle:
                handle.write(b"RIFF....WEBP" + bytes([65 + n]) * 4)
        self.db.rows[GID]["result"]["input_refs"] = [{"key": k, "mime": "image/webp"} for k in KEYS]

    async def publish(self, body):
        headers = dict(ORIGIN, **{"X-CSRF-Token": await self.csrf()})
        return await self.client.post(f"/api/history/{GID}/trend", json=body, headers=headers)

    async def test_two_inputs_need_an_explicit_choice_and_nothing_is_picked_automatically(self):
        for body in ({}, {"style_ref": 5}, {"style_ref": -1}, {"style_ref": True}, {"style_ref": "0"}):
            resp = await self.publish(body)
            self.assertEqual(resp.status, 400, body)
            self.assertTrue((await resp.json())["style_ref_required"])
        self.assertEqual(self.db.rows[GID]["trend_status"], "none")

    async def test_chosen_reference_becomes_public_and_the_other_photo_never_does(self):
        self.assertEqual((await self.publish({"style_ref": 1})).status, 200)
        self.assertEqual(self.db.rows[GID]["style_ref_key"], KEYS[1])
        self.assertEqual(await self.db.moderate_trend(GID, True), "ok")
        item = (await (await self.client.get("/api/public/trends")).json())["items"][0]
        self.assertEqual(item["style_ref_url"], f"/api/public/trends/{GID}/media?part=style")
        body = await (await self.client.get(item["style_ref_url"])).read()
        self.assertEqual(body, b"RIFF....WEBP" + b"B" * 4)
        self.assertNotIn("before_url", item)
        for key in KEYS:
            self.assertNotIn(key, str(item))

    async def test_none_publishes_without_any_photo_reference(self):
        self.assertEqual((await self.publish({"style_ref": "none"})).status, 200)
        await self.db.moderate_trend(GID, True)
        item = (await (await self.client.get("/api/public/trends")).json())["items"][0]
        self.assertNotIn("style_ref_url", item)
        self.assertEqual((await self.client.get(f"/api/public/trends/{GID}/media?part=style")).status, 404)

    async def test_single_reference_work_keeps_the_old_flow(self):
        self.db.rows[GID]["result"].pop("input_refs")
        resp = await self.publish({})
        self.assertEqual((resp.status, (await resp.json())["status"]), (200, "pending"))

    async def test_author_only_can_see_input_copies(self):
        self.assertEqual((await self.client.get(f"/api/history/{GID}/input/0")).status, 200)
        self.assertEqual((await self.client.get(f"/api/history/{GID}/input/9")).status, 404)
        self.assertEqual((await self.client.get(f"/api/history/{GID}/input/x")).status, 404)
        self.db.rows[GID]["user_id"] += 1
        self.assertEqual((await self.client.get(f"/api/history/{GID}/input/0")).status, 404)

    def test_helpers_ignore_malformed_input_refs(self):
        self.assertEqual(Database.input_refs({"input_refs": "x"}), [])
        self.assertEqual(Database.input_refs({"input_refs": [{"key": "a"}, 5, {}]}), [{"key": "a"}])
        self.assertEqual(Database.input_refs(None), [])


if __name__ == "__main__":
    unittest.main()
