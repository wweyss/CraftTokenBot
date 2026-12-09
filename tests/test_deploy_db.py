import unittest
from unittest.mock import patch

from deploy_db import APP_ROLE, MIGRATOR_ROLE, checked_url


class DeployTargetTests(unittest.TestCase):
    def test_allowed_targets(self):
        for role in (APP_ROLE, MIGRATOR_ROLE):
            with patch.dict("os.environ", {"DATABASE_URL": f"postgresql+asyncpg://{role}:fake%40pw@db:5432/gptstudio"}):
                self.assertEqual(checked_url(role).password, "fake@pw")

    def test_rejects_wrong_role_host_database_port_and_options(self):
        for dsn in (
            "postgresql+asyncpg://gptstudio_migrator:fake@db:5432/gptstudio",
            "postgresql+asyncpg://gptstudio_app:fake@external:5432/gptstudio",
            "postgresql+asyncpg://gptstudio_app:fake@db:5432/gptstudio_staging",
            "postgresql+asyncpg://gptstudio_app:fake@db:5433/gptstudio",
            "postgresql+asyncpg://gptstudio_app@db:5432/gptstudio",
            "postgresql+asyncpg://gptstudio_app:fake@db:5432/gptstudio?host=external",
        ):
            with self.subTest(dsn=dsn), patch.dict("os.environ", {"DATABASE_URL": dsn}):
                with self.assertRaises(RuntimeError):
                    checked_url(APP_ROLE)
