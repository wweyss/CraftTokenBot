"""Unified trends catalog: the two switches, the ZIP / JSON import (dry-run, idempotency, conflicts, hostile archives, rollback),
user-submission moderation and the per-model prompt limits. In-memory DB + temp storage; no network, no paid API."""
import hashlib
import io
import json
import os
import struct
import unittest
import zipfile
from datetime import datetime, timezone
from unittest import mock

import aiohttp

import models_catalog as mc
import trend_import as ti
from test_admin_trends_refs import PNG, AdminTrendCase, AdminTrendDB
from test_sprint6_jobs import JobCase

WEBP = b"RIFF" + struct.pack("<I", 20) + b"WEBPVP8 " + b"\x00" * 24


def item(num, title, model="Nano Banana Pro", refs=1, data=PNG, name=None, **over):
    name = name or f"{num:02d}_x.png"
    entry = {"id": num, "title": title, "model": model, "status": "accepted", "publish_candidate": True, "category": "Тест",
             "assets": [{"file": name, "sha256": hashlib.sha256(data).hexdigest()}], "prompt": f"Prompt {num} woman hair eyes",
             "reference_count_min": refs, "presentation": "image", "review_notes": ""}
    entry.update(over)
    return entry, {name: data}


def build_zip(entries, extra=None, catalog_name="launch_catalog.json"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        files = {}
        for _, media in entries:
            files.update(media)
        z.writestr(catalog_name, json.dumps([e for e, _ in entries], ensure_ascii=False))
        for name, data in {**files, **(extra or {})}.items():
            z.writestr(name, data)
    return buf.getvalue()


class ImportDB(AdminTrendDB):
    fail_import = False

    async def apply_site_import(self, admin_id, ops):
        if self.fail_import:
            raise RuntimeError("db down")
        staged, nid = {k: dict(v) for k, v in self.cards.items()}, self.nid
        out = []
        for op, tid, data in ops:
            now = datetime.now(timezone.utc)
            if op == "create":
                nid += 1
                row = {"id": nid, "created_at": now, "updated_at": now, "created_by": admin_id, **data}
            else:
                row = staged[tid]
                row.update(data)
                row["updated_at"] = now
            staged[row["id"]] = row
            out.append(dict(row))
        self.cards, self.nid = staged, nid
        return out


class ImportCase(AdminTrendCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.db.__class__ = ImportDB
        self.db.fail_import = False
        self._env = mock.patch.dict(os.environ, {"ADMIN_IDS": "777"})
        self._env.start()
        self.db.tg[self.uid] = 777

    async def asyncTearDown(self):
        self._env.stop()
        await super().asyncTearDown()

    def stored(self):
        return sorted(f for _, _, fs in os.walk(os.path.join(self.tmp.name, "site")) for f in fs)

    async def run_import(self, data, mode="dry", overwrite="0", filename="p.zip", headers=None):
        fd = aiohttp.FormData(default_to_multipart=True)
        fd.add_field("mode", mode)
        fd.add_field("overwrite", overwrite)
        fd.add_field("file", data, filename=filename, content_type="application/zip")
        r = await self.client.post("/api/web/admin/site-trends/import", data=fd, headers=headers or await self.hdr_csrf())
        return r.status, await r.json()


class ImportFlowTests(ImportCase):
    async def test_dry_run_reports_and_writes_nothing(self):
        pkg = build_zip([item(1, "Один"), item(2, "Два", model="Seedream 5.5"), item(3, "Три", model="Veo 3.1", refs=0)])
        status, body = await self.run_import(pkg)
        self.assertEqual((status, body["dry_run"]), (200, True))
        self.assertEqual((body["counts"]["create"], body["counts"]["error"]), (3, 0))
        self.assertEqual((self.db.cards, self.stored()), ({}, []))
        by = {i["ref"]: i for i in body["items"]}
        self.assertEqual((by["launch-01"]["model"], by["launch-02"]["model"]), ("banana_pro", "seedream55"))
        self.assertFalse(by["launch-03"]["enabled"])  # video models are never published in trends

    async def test_commit_creates_cards_with_both_switches_and_is_idempotent(self):
        pkg = build_zip([item(1, "Один"), item(42, "Афиша", refs=1)])
        status, body = await self.run_import(pkg, "commit")
        self.assertEqual((status, body["saved"]), (200, 2))
        cards = sorted(self.db.cards.values(), key=lambda r: r["ref_id"])
        self.assertTrue(all(c["in_trends"] and c["in_hero"] and c["enabled"] and c["created_by"] == self.uid for c in cards))
        self.assertTrue(cards[0]["prompt"].startswith("PRIORITY NOTE"))  # reference photo beats the demo avatar
        self.assertEqual(cards[0]["demo_prompt"], "Prompt 1 woman hair eyes")  # the original is kept apart
        self.assertEqual(cards[1]["sort_order"], 0)  # the owner's Hero order: 42 first
        files = self.stored()
        self.assertEqual(len(files), 2)
        again = await self.run_import(pkg, "commit")
        self.assertEqual((again[1]["counts"]["skip"], again[1]["counts"]["create"]), (2, 0))
        self.assertEqual((len(self.db.cards), self.stored()), (2, files))  # restart-safe: no duplicates, no new files
        for placement, n in (("hero", 2), ("trend", 2)):
            public = await (await self.client.get(f"/api/public/site-trends?placement={placement}")).json()
            self.assertEqual(len(public["items"]), n)
            self.assertNotIn("demo_prompt", public["items"][0])

    async def test_before_after_pair_and_model_without_photo_input(self):
        before = item(6, "Вернуть", model="GPT Image 2", name="06_before.png", presentation="before_after")[0]
        before["assets"].append({"file": "06_after.webp", "sha256": hashlib.sha256(WEBP).hexdigest()})
        pkg = build_zip([(before, {"06_before.png": PNG, "06_after.webp": WEBP}), item(7, "Лайт", model="flux", name="07.png")])
        status, body = await self.run_import(pkg, "commit")
        self.assertEqual(status, 200)
        pair = next(c for c in self.db.cards.values() if c["ref_id"] == "launch-06")
        self.assertEqual((pair["kind"], pair["media_mime"], pair["before_mime"]), ("before_after", "image/webp", "image/png"))
        lite = next(c for c in self.db.cards.values() if c["ref_id"] == "launch-07")
        self.assertFalse(lite["enabled"])
        self.assertIn("фото", lite["disabled_reason"])  # switched off with a reason, never silently replaced
        public = await (await self.client.get("/api/public/site-trends?placement=hero")).json()
        self.assertEqual([i["title"] for i in public["items"]], ["Вернуть"])

    async def test_manual_edit_is_not_overwritten_without_consent(self):
        await self.run_import(build_zip([item(1, "Один")]), "commit")
        card = next(iter(self.db.cards.values()))
        r = await self.client.put(f"/api/web/admin/site-trends/{card['id']}", data=self.form(title="Моё имя"), headers=await self.hdr_csrf())
        self.assertEqual(r.status, 200)
        self.assertTrue(self.db.cards[card["id"]]["manual_edit"])
        changed = build_zip([item(1, "Один", prompt="Prompt changed")])
        status, body = await self.run_import(changed, "commit")
        self.assertEqual((body["counts"]["conflict"], self.db.cards[card["id"]]["title"]), (1, "Моё имя"))
        status, body = await self.run_import(changed, "commit", overwrite="1")
        self.assertEqual((body["counts"]["update"], self.db.cards[card["id"]]["title"], self.db.cards[card["id"]]["manual_edit"]), (1, "Один", False))

    async def test_hand_made_card_is_adopted_not_duplicated(self):
        r = await self.create("hero", title="Афиша вручную", model="gpt_image")
        manual = (await r.json())["item"]
        pkg = build_zip([item(42, "Афиша музыкального фестиваля", model="GPT Image 2", data=PNG)])
        status, body = await self.run_import(pkg, "commit")
        self.assertEqual((status, body["counts"]["adopt"], body["counts"]["create"]), (200, 1, 0))
        self.assertEqual(len(self.db.cards), 1)
        row = self.db.cards[manual["id"]]
        self.assertEqual((row["title"], row["ref_id"]), ("Афиша вручную", "launch-42"))  # the hand-made content stays
        self.assertEqual(len(self.stored()), 1)

    async def test_package_errors_block_the_whole_commit(self):
        good, bad = item(1, "Один"), item(2, "Два")
        bad[0]["assets"][0]["sha256"] = "0" * 64
        status, body = await self.run_import(build_zip([good, bad]), "commit")
        self.assertEqual((status, body["counts"]["error"]), (409, 1))
        self.assertEqual((self.db.cards, self.stored()), ({}, []))
        broken = item(3, "Три")
        broken[0]["prompt"] = ""
        self.assertEqual((await self.run_import(build_zip([broken]), "commit"))[0], 409)
        missing = item(4, "Четыре", name="nope.png")
        self.assertEqual((await self.run_import(build_zip([(missing[0], {})]), "commit"))[0], 409)
        notimg = item(5, "Пять", data=b"<html>no</html>")
        self.assertEqual((await self.run_import(build_zip([notimg]), "commit"))[0], 409)

    async def test_database_failure_rolls_back_and_removes_new_files(self):
        self.db.fail_import = True
        status, body = await self.run_import(build_zip([item(1, "Один"), item(2, "Два")]), "commit")
        self.assertEqual(status, 500)
        self.assertEqual((self.db.cards, self.stored()), ({}, []))

    async def test_json_only_catalog_without_media_cannot_create(self):
        entry = item(1, "Один")[0]
        status, body = await self.run_import(json.dumps([entry]).encode(), "commit", filename="c.json")
        self.assertEqual(status, 409)
        self.assertEqual(body["items"][0]["action"], "error")


class HostilePackageTests(ImportCase):
    async def expect_refused(self, data, status=400):
        got, body = await self.run_import(data, "commit")
        self.assertEqual((got, body["ok"]), (status, False))
        self.assertEqual((self.db.cards, self.stored()), ({}, []))

    async def test_zip_slip_absolute_and_backslash_names(self):
        for name in ("../evil.png", "a/../../evil.png", "/abs.png", "C:/x.png", "..\\x.png"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("launch_catalog.json", "[]")
                z.writestr(zipfile.ZipInfo(name), PNG)
            await self.expect_refused(buf.getvalue())

    async def test_symlink_member_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("launch_catalog.json", "[]")
            info = zipfile.ZipInfo("link.png")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            z.writestr(info, "/etc/passwd")
        await self.expect_refused(buf.getvalue())

    async def test_zip_bomb_and_entry_flood(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("launch_catalog.json", "[]")
            z.writestr("bomb.bin", b"\0" * (6 * 1024 * 1024))
        await self.expect_refused(buf.getvalue())
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("launch_catalog.json", "[]")
            for n in range(ti.MAX_ENTRIES + 1):
                z.writestr(f"f{n}.txt", "x")
        await self.expect_refused(buf.getvalue())

    async def test_not_a_zip_missing_catalog_and_encrypted_json(self):
        await self.expect_refused(b"%PDF-1.4 nothing")
        await self.expect_refused(b"")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("readme.txt", "x")
        await self.expect_refused(buf.getvalue())
        await self.expect_refused(build_zip([item(1, "x")], catalog_name="launch_catalog.json").replace(b"launch_catalog.json", b"launch_catalogXjson"))

    async def test_asset_path_traversal_inside_the_catalog(self):
        entry = item(1, "Один")[0]
        entry["assets"][0]["file"] = "../../etc/passwd"
        status, body = await self.run_import(build_zip([(entry, {})]), "commit")
        self.assertEqual((status, body["counts"]["error"]), (409, 1))

    async def test_xss_in_titles_is_data_not_markup(self):
        status, body = await self.run_import(build_zip([item(1, "<img src=x onerror=alert(1)>")]), "commit")
        self.assertEqual(status, 200)  # stored as plain text; every page renders it with textContent
        self.assertEqual(next(iter(self.db.cards.values()))["title"], "<img src=x onerror=alert(1)>")


class ImportAccessTests(ImportCase):
    async def test_non_admin_anonymous_and_missing_csrf(self):
        pkg = build_zip([item(1, "Один")])
        self.db.tg[self.uid] = 5
        self.assertEqual((await self.run_import(pkg, "commit"))[0], 404)
        self.db.tg[self.uid] = 777
        self.assertEqual((await self.run_import(pkg, "commit", headers=self.hdr()))[0], 403)
        self.client.session.cookie_jar.clear()
        self.assertEqual((await self.run_import(pkg, "commit", headers=self.hdr()))[0], 404)
        self.assertEqual((self.db.cards, self.stored()), ({}, []))


class UnifiedCatalogTests(ImportCase):
    async def test_two_switches_and_scope(self):
        r = await self.create("trend", title="Раз", in_trends="1", in_hero="0")
        a = (await r.json())["item"]
        r = await self.create("trend", title="Два", in_trends="0", in_hero="1")
        b = (await r.json())["item"]
        self.assertEqual((a["in_trends"], a["in_hero"], b["in_trends"], b["in_hero"]), (True, False, False, True))
        trend = await (await self.client.get("/api/public/site-trends?placement=trend")).json()
        hero = await (await self.client.get("/api/public/site-trends?placement=hero")).json()
        self.assertEqual(([i["title"] for i in trend["items"]], [i["title"] for i in hero["items"]]), (["Раз"], ["Два"]))
        h = await self.hdr_csrf()
        self.db.cards[b["id"]]["created_by"] = 99999  # somebody else's card
        self.db.cards[a["id"]]["created_by"] = self.uid
        mine = await (await self.client.get("/api/web/admin/site-trends?scope=mine", headers=h)).json()
        every = await (await self.client.get("/api/web/admin/site-trends?scope=all", headers=h)).json()
        self.assertEqual(([i["title"] for i in mine["items"]], len(every["items"])), (["Раз"], 2))
        r = await self.client.put(f"/api/web/admin/site-trends/{a['id']}", data=self.form(in_hero="1"), headers=h)
        self.assertTrue((await r.json())["item"]["in_hero"])

    async def test_prompt_up_to_4000_and_before_after_in_hero(self):
        self.assertEqual((await self.create("hero", prompt="я" * 4000)).status, 201)
        self.assertEqual((await self.create("hero", prompt="я" * 4001)).status, 400)
        h = await self.hdr_csrf()
        fd = self.form(placement="hero", kind="before_after", title="Пара")
        fd.add_field("media", PNG, filename="a.png", content_type="image/png")
        fd.add_field("before", PNG, filename="b.png", content_type="image/png")
        self.assertEqual((await self.client.post("/api/web/admin/site-trends", data=fd, headers=h)).status, 201)

    async def test_shared_media_file_survives_deleting_one_card(self):
        await self.run_import(build_zip([item(1, "Один")]), "commit")
        card = next(iter(self.db.cards.values()))
        twin = dict(card, id=card["id"] + 50, ref_id=None)
        self.db.cards[twin["id"]] = twin  # another card pointing at the same file
        r = await self.client.delete(f"/api/web/admin/site-trends/{card['id']}", headers=await self.hdr_csrf())
        self.assertEqual(r.status, 200)
        self.assertEqual(len(self.stored()), 1)
        r = await self.client.delete(f"/api/web/admin/site-trends/{twin['id']}", headers=await self.hdr_csrf())
        self.assertEqual(self.stored(), [])


class ModelMappingTests(unittest.TestCase):
    def test_launch_models_resolve_to_catalog_keys(self):
        for name, key in (("Nano Banana Pro", "banana_pro"), ("Seedream 5.5", "seedream55"), ("GPT Image 2", "gpt_image"), ("FLUX 3.1", "flux31"),
                          ("Nano Banana 3", "banana3"), ("Seedream", "seedream55")):
            self.assertEqual(ti.resolve_model(name)[0], key)
            self.assertEqual(ti.model_problem(key, 2), "")
        self.assertEqual(ti.resolve_model("Midjourney")[0], "")
        self.assertTrue(ti.model_problem("veo", 0))
        self.assertTrue(ti.model_problem("flux_dev", 2))  # takes one photo only
        self.assertTrue(ti.model_problem("flux", 1))

    def test_clean_name(self):
        self.assertEqual(ti.clean_name("a/b.png"), "a/b.png")
        for bad in ("../a", "/a", "a\\b", "C:/a", "a/../../b", "", "a\x00b"):
            self.assertIsNone(ti.clean_name(bad), bad)


class PromptLimitTests(JobCase):
    def test_per_model_caps(self):
        self.assertEqual([mc.prompt_cap(mc.ALL[k]) for k in ("kling_image", "kling_5", "kling_10")], [2500, 2500, 2500])
        for key in ("banana_pro", "banana3", "seedream55", "flux31", "veo", "gpt_image"):
            self.assertEqual(mc.prompt_cap(mc.ALL[key]), 4000)

    async def test_server_refuses_a_prompt_over_the_model_limit(self):
        with mock.patch.dict(os.environ, {"FAL_KEY": "k"}):
            r = await self.post(self.form(model="kling_image", prompt="а" * 2501))
            self.assertEqual(r.status, 400)
            self.assertEqual((await r.json())["max_prompt"], 2500)
            self.assertEqual(self.db.wallet["paid"], 100)  # nothing reserved
            r = await self.post(self.form(model="flux", prompt="а" * 4000))
            self.assertEqual(r.status, 202)
