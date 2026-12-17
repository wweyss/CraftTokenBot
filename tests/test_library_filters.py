"""Library list: refunded failures are hidden, unrefunded ones stay reportable; music models expose their description caps."""
import inspect
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import database
import models_catalog as mc


class LibraryFilterTests(unittest.TestCase):
    def test_history_query_hides_only_refunded_failures(self):
        src = inspect.getsource(database.Database.list_generations)
        self.assertIn("NOT (status = 'failed' AND COALESCE(refunded, false))", src)
        self.assertNotIn("status <> 'failed'", src)


class StyleCapTests(unittest.IsolatedAsyncioTestCase):
    async def test_music_items_carry_style_caps(self):
        with patch.object(mc.openrouter_pricing, "get_catalog", AsyncMock(return_value={})), \
                patch.object(mc.openrouter_pricing, "get_media_catalog", AsyncMock(return_value={})), \
                patch.object(mc, "get_usd_rub", AsyncMock(return_value=Decimal(93))):
            items = {i["key"]: i for i in await mc.storefront()}
        self.assertEqual((items["suno"]["style_cap"], items["suno"]["style_cap_auto"]), (1000, 500))
        self.assertEqual(items["ace_step"]["style_cap"], items["ace_step"]["style_cap_auto"])
        self.assertNotIn("style_cap", items["flux_dev"])


if __name__ == "__main__":
    unittest.main()
