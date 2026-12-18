import csv
import io
import unittest
from datetime import datetime, timezone

from marketing.report import CoverageUnavailable, cohort_csv, report_period, safe_text_cell


class ReportTests(unittest.TestCase):
    def test_bounds_and_coverage(self):
        start = "2026-12-01T00:00:00+03:00"
        end = "2026-12-02T00:00:00+03:00"
        cutoff = "2026-12-03T00:00:00+03:00"
        with self.assertRaises(CoverageUnavailable):
            report_period(start, end, cutoff, None)
        with self.assertRaises(CoverageUnavailable):
            report_period(start, end, cutoff, end)
        with self.assertRaises(ValueError):
            report_period(start, cutoff, end, start)
        with self.assertRaises(ValueError):
            report_period(start, end, "2028-01-01T00:00:00+03:00", start)
        period = report_period(start, end, cutoff, start)
        self.assertEqual(period["start"], datetime(2026, 11, 30, 21, tzinfo=timezone.utc))

    def test_csv_escapes_excel_formulas_and_preserves_known_zero(self):
        rows = list(csv.reader(io.StringIO(cohort_csv([dict(
            campaign_name="  =HYPERLINK(1)", platform_name="Канал",
            utm_source="@test", new_registrations=0, activated_users=0,
        )]).lstrip("\ufeff")), delimiter=";"))
        self.assertEqual(rows[1][:6], ["", "'  =HYPERLINK(1)", "Канал", "'@test", "0", "0"])
        self.assertEqual(safe_text_cell("\nhello"), "'\nhello")
        self.assertEqual(safe_text_cell(None), "")
