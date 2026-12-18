import io
import unittest
from PIL import Image
import support_media


class ScreenshotTests(unittest.TestCase):
    def png(self):
        buf = io.BytesIO()
        Image.new("RGBA", (40, 20), (0, 0, 0, 0)).save(buf, "PNG", pnginfo=None)
        return buf.getvalue()

    def test_decoded_and_reencoded(self):
        raw = support_media.normalize_screenshot(self.png())
        with Image.open(io.BytesIO(raw)) as im:
            self.assertEqual((im.format, im.mode, im.size), ("JPEG", "RGB", (40, 20)))
            self.assertEqual(im.getpixel((0, 0)), (255, 255, 255))
            self.assertNotIn("exif", im.info)

    def test_fake_and_oversize_rejected(self):
        for raw in (b"<svg/>", b"", b"x" * (support_media.MAX_BYTES + 1)):
            with self.assertRaises((ValueError, OSError)):
                support_media.normalize_screenshot(raw)
        buf = support_media.LimitedBuffer()
        with self.assertRaises(ValueError):
            buf.write(b"x" * (support_media.MAX_BYTES + 1))

    def test_reject_large_pixel_count(self):
        from unittest.mock import patch
        with patch.object(support_media, "MAX_PIXELS", 10):
            with self.assertRaises(ValueError):
                support_media.normalize_screenshot(self.png())

    def test_alert_contains_no_content(self):
        notice = support_media.notice_text(17, source="Telegram", updated=True, attachment=True)
        self.assertIn("Дополнение к обращению №17", notice)
        self.assertIn("Есть скриншот", notice)


import os
import uuid
from database import Database


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class AttachmentDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_attachment_rows_and_owner_checks(self):
        db = Database(os.environ["TEST_DATABASE_URL"])
        rid = None
        uid = 10**12 + uuid.uuid4().int % 10**11
        try:
            await db.init()
            rid = await db.add_support_request(uid, "ticket", "Скриншот", attachment_key="first.jpg")
            self.assertEqual(await db.add_user_support_message(rid, uid + 1, " чужой ", attachment_key="wrong.jpg"), "missing")
            self.assertEqual(await db.add_user_support_message(rid, uid, "второй", attachment_key="second.jpg"), "ok")
            rows = await db.support_attachments(rid)
            self.assertEqual([r["attachment_key"] for r in rows], ["first.jpg", "second.jpg"])
            await db.set_support_status(rid, "done")
            self.assertEqual(await db.add_user_support_message(rid, uid, "после закрытия", attachment_key="closed.jpg"), "closed")
            removed = []
            self.assertEqual(await db.delete_support_request(rid, removed_attachments=removed), "deleted")
            self.assertCountEqual(removed, ["first.jpg", "second.jpg"])
            self.assertEqual(await db.support_attachments(rid), [])
            rid = None
        finally:
            if rid is not None:
                await db.set_support_status(rid, "done")
                await db.delete_support_request(rid)
            await db.close()
