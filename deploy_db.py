"""Production-only preflight and Alembic entrypoint; never print connection secrets."""
import asyncio
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from database import Database, database_url, query

DB_NAME = "gptstudio"
APP_ROLE = "gptstudio_app"
MIGRATOR_ROLE = "gptstudio_migrator"
TABLES = {
    "users": ("SELECT", "INSERT", "UPDATE"),
    "wallets": ("SELECT", "INSERT", "UPDATE"),
    "ledger": ("SELECT", "INSERT", "UPDATE"),  # UPDATE: capture_ledger_entry settles amount/api_usd of a reserve
    "dialogs": ("SELECT", "INSERT", "DELETE"),
    "preferences": ("SELECT", "INSERT", "UPDATE"),
    "messages": ("SELECT", "INSERT"),
    "ai_attempts": ("SELECT", "INSERT", "DELETE"),
    "image_trial": ("SELECT", "INSERT"),
    "image_retry": ("SELECT", "INSERT"),
    "request_claims": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "auth_identities": ("SELECT", "INSERT", "UPDATE"),
    "web_sessions": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "auth_challenges": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "generation_jobs": ("SELECT", "INSERT", "UPDATE"),
    "marketing_campaigns": ("SELECT", "INSERT"),
    "marketing_placements": ("SELECT", "INSERT", "UPDATE"),
    "marketing_changes": ("SELECT", "INSERT"),
    "marketing_clicks": ("SELECT", "INSERT"),
    "marketing_events": ("SELECT", "INSERT"),
    "marketing_account_touches": ("SELECT", "INSERT"),
    "alembic_version": ("SELECT",),
}


def checked_url(role):
    url = make_url(database_url())
    if (url.drivername, url.host, url.port, url.database, url.username) != (
        "postgresql+asyncpg", "db", 5432, DB_NAME, role
    ) or not url.password or url.query:
        raise RuntimeError("Unexpected deployment database URL")
    return url


async def check(role, *, app_permissions=False):
    url = checked_url(role)
    db = Database(url.render_as_string(hide_password=False))
    try:
        async with db.engine.connect() as conn:
            identity = (await query(conn, """
                SELECT current_database(), current_user, current_schema()
            """)).one()
            if tuple(identity) != (DB_NAME, role, "public"):
                raise RuntimeError("Unexpected database identity")
            privileged = (await query(conn, """
                SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                FROM pg_roles WHERE rolname=current_user
            """)).scalar_one()
            if privileged:
                raise RuntimeError("Deployment role has excessive privileges")
            has_create = (await query(conn, "SELECT has_schema_privilege(current_user, 'public', 'CREATE')")).scalar_one()
            if has_create != (role == MIGRATOR_ROLE):
                raise RuntimeError("Unexpected schema permissions")
            if app_permissions:
                for table, privileges in TABLES.items():
                    for privilege in privileges:
                        allowed = (await query(conn, """
                            SELECT has_table_privilege(current_user, :table_name, :privilege)
                        """, table_name="public." + table, privilege=privilege)).scalar_one()
                        if not allowed:
                            raise RuntimeError("Missing application table permission")
                for protected in ("ledger", "auth_identities", "generation_jobs", "marketing_campaigns", "marketing_placements", "marketing_changes", "marketing_clicks", "marketing_events", "marketing_account_touches"):
                    for privilege in ("DELETE", "TRUNCATE"):
                        if (await query(conn, """
                            SELECT has_table_privilege(current_user, :table_name, :privilege)
                        """, table_name="public." + protected, privilege=privilege)).scalar_one():
                            raise RuntimeError("Application can delete protected entries")
                if not (await query(conn, "SELECT has_sequence_privilege(current_user, 'public.web_account_seq', 'USAGE')")).scalar_one():
                    raise RuntimeError("Missing sequence permission")
                for table in ("ledger", "dialogs", "messages", "ai_attempts", "auth_identities", "web_sessions", "auth_challenges"):
                    sequence = (await query(conn, """
                        SELECT pg_get_serial_sequence(:table_name, 'id')
                    """, table_name="public." + table)).scalar_one()
                    if not sequence or not (await query(conn, """
                        SELECT has_sequence_privilege(current_user, :seq, 'USAGE')
                    """, seq=sequence)).scalar_one():
                        raise RuntimeError("Missing sequence permission")
            present = (await query(conn, """
                SELECT to_regclass('public.alembic_version') IS NOT NULL
            """)).scalar_one()
            revisions = (await query(conn, "SELECT version_num FROM public.alembic_version ORDER BY version_num")).scalars().all() if present else []
        if app_permissions:
            await db.init()
        return ",".join(revisions) or "EMPTY"
    finally:
        await db.close()


def main():
    if len(sys.argv) != 2:
        raise RuntimeError("Expected one deployment command")
    action = sys.argv[1]
    if action == "app-target":
        asyncio.run(check(APP_ROLE))
        print("APP TARGET OK")
    elif action == "app-check":
        asyncio.run(check(APP_ROLE, app_permissions=True))
        print("APP DATABASE OK")
    elif action == "revision":
        print(asyncio.run(check(MIGRATOR_ROLE)))
    elif action == "migrate":
        asyncio.run(check(MIGRATOR_ROLE))
        command.upgrade(Config("alembic.ini"), "head")
        print("DATABASE MIGRATION OK")
    else:
        raise RuntimeError("Unknown deployment command")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never put raw driver errors or connection URLs into GitHub Actions logs.
        print("DATABASE DEPLOY CHECK FAILED:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
