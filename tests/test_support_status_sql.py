"""set_support_status: the status parameter is typed once (CAST) so asyncpg cannot raise AmbiguousParameterError (no real DB)."""
import asyncio
import unittest

import database


class _Result:
    def scalar_one_or_none(self):
        return 1


class _Conn:
    def __init__(self, log):
        self.log = log

    async def execute(self, statement, params):
        self.log.append((str(statement), params))
        return _Result()


class _Begin:
    def __init__(self, log):
        self.conn = _Conn(log)

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *a):
        return False


class SupportStatusSqlTests(unittest.TestCase):
    def run_status(self, status):
        log = []
        db = database.Database.__new__(database.Database)
        db.engine = type("E", (), {"begin": lambda self: _Begin(log)})()
        ok = asyncio.run(db.set_support_status(7, status))
        return ok, log

    def test_done_rejected_and_reopened_use_cast_parameter(self):
        for status in ("done", "rejected", "new"):   # "new" is the open state of a ticket
            ok, log = self.run_status(status)
            sql, params = log[0]
            self.assertTrue(ok)
            self.assertEqual(params["s"], status)
            self.assertEqual(sql.count("CAST(:s AS varchar)"), 2, sql)
            self.assertNotIn("status=:s", sql)
            self.assertNotIn("WHEN :s", sql)

    def test_unknown_status_is_rejected(self):
        with self.assertRaises(ValueError):
            self.run_status("open")


if __name__ == "__main__":
    unittest.main()
