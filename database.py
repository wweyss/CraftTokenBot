"""PostgreSQL-only storage for GPT Studio; async SQLAlchemy Core."""
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SCHEMA_REVISION = "0001_postgresql"
# Transaction-scoped lock shared by every bot process for the global AI quota.
AI_QUOTA_LOCK = 817263041
STARTER_CT = 100  # Non-monetary beta credits; not a commercial wallet.


def database_url(value=None):
    url = (value if value is not None else os.getenv("DATABASE_URL", "")).strip()
    if not url.startswith("postgresql+asyncpg://"):
        raise ValueError("DATABASE_URL must use postgresql+asyncpg://")
    return url


async def query(conn, sql, **params):
    return await conn.execute(text(sql), params)


class Database:
    def __init__(self, url=None):
        self.engine = create_async_engine(
            database_url(url), pool_pre_ping=True, pool_size=5, max_overflow=5,
            pool_timeout=10, hide_parameters=True, connect_args={"timeout": 10, "command_timeout": 15},
        )

    async def init(self):
        # Deployment applies migrations separately; never silently create/reset a database.
        async with self.engine.connect() as conn:
            revisions = (await query(conn, "SELECT version_num FROM alembic_version")).scalars().all()
            if revisions != [SCHEMA_REVISION]:
                raise RuntimeError("Unexpected database schema; apply the approved Alembic migration")

    async def close(self):
        await self.engine.dispose()

    async def ensure_user(self, user_id, username):
        async with self.engine.begin() as conn:
            inserted = (await query(conn, """
                INSERT INTO users(user_id, username) VALUES (:uid, :name)
                ON CONFLICT (user_id) DO NOTHING RETURNING user_id
            """, uid=user_id, name=username)).scalar_one_or_none()
            if inserted is not None:
                await query(conn, "INSERT INTO wallets(user_id, balance) VALUES (:uid, :amount)",
                            uid=user_id, amount=STARTER_CT)
                await query(conn, """
                    INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, 'Стартовый бонус')
                """, uid=user_id, amount=STARTER_CT)
            else:
                await query(conn, "UPDATE users SET username=:name WHERE user_id=:uid", uid=user_id, name=username)
            await query(conn, """
                INSERT INTO preferences(user_id) VALUES (:uid) ON CONFLICT (user_id) DO NOTHING
            """, uid=user_id)
            return (await query(conn, "SELECT balance FROM wallets WHERE user_id=:uid", uid=user_id)).scalar_one()

    async def change_balance(self, user_id, amount, reason):
        if not isinstance(amount, int) or isinstance(amount, bool) or amount == 0:
            return False
        async with self.engine.begin() as conn:
            updated = (await query(conn, """
                UPDATE wallets SET balance=balance+:amount
                WHERE user_id=:uid AND balance+:amount >= 0 RETURNING user_id
            """, amount=amount, uid=user_id)).scalar_one_or_none()
            if updated is not None:
                await query(conn, "INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, :reason)",
                            uid=user_id, amount=amount, reason=reason)
            return updated is not None

    async def ledger(self, user_id):
        async with self.engine.connect() as conn:
            return (await query(conn, """
                SELECT amount, reason, created_at FROM ledger WHERE user_id=:uid ORDER BY id DESC LIMIT 10
            """, uid=user_id)).mappings().all()

    async def profile_stats(self, user_id):
        async with self.engine.connect() as conn:
            result = await query(conn, """
                SELECT (SELECT COUNT(*) FROM dialogs WHERE user_id=:uid) AS dialogs,
                       (SELECT COUNT(*) FROM messages m JOIN dialogs d ON d.id=m.dialog_id
                        WHERE d.user_id=:uid AND m.role='user') AS requests
            """, uid=user_id)
            return dict(result.mappings().one())

    async def _preference(self, user_id, column):
        # Column names are chosen exclusively by internal methods.
        if column not in {"mode", "section", "ai_enabled", "model_slot"}:
            raise ValueError("Unknown preference")
        async with self.engine.connect() as conn:
            return (await query(conn, f"SELECT {column} FROM preferences WHERE user_id=:uid", uid=user_id)).scalar_one()

    async def mode(self, user_id):
        return await self._preference(user_id, "mode")

    async def section(self, user_id):
        return await self._preference(user_id, "section")

    async def ai_enabled(self, user_id):
        return await self._preference(user_id, "ai_enabled")

    async def model_slot(self, user_id):
        return await self._preference(user_id, "model_slot")

    async def _set_preference(self, user_id, column, value):
        if column not in {"mode", "section", "ai_enabled"}:
            raise ValueError("Unknown preference")
        async with self.engine.begin() as conn:
            await query(conn, f"UPDATE preferences SET {column}=:value WHERE user_id=:uid", value=value, uid=user_id)

    async def set_section(self, user_id, section):
        if section not in ("home", "chat", "studio", "catalog", "profile", "wallet", "history", "help"):
            raise ValueError("Unknown section")
        await self._set_preference(user_id, "section", section)

    async def set_mode(self, user_id, mode):
        if mode not in ("fast", "creative"):
            raise ValueError("Unknown mode")
        await self._set_preference(user_id, "mode", mode)

    async def set_ai_enabled(self, user_id, enabled):
        await self._set_preference(user_id, "ai_enabled", bool(enabled))

    async def _lock_preferences(self, conn, user_id):
        return (await query(conn, """
            SELECT dialog_id, model_slot FROM preferences WHERE user_id=:uid FOR UPDATE
        """, uid=user_id)).mappings().one()

    async def _insert_dialog(self, conn, user_id):
        return (await query(conn, "INSERT INTO dialogs(user_id) VALUES (:uid) RETURNING id", uid=user_id)).scalar_one()

    async def new_dialog(self, user_id):
        async with self.engine.begin() as conn:
            await self._lock_preferences(conn, user_id)
            dialog = await self._insert_dialog(conn, user_id)
            await query(conn, "UPDATE preferences SET dialog_id=:dialog WHERE user_id=:uid", dialog=dialog, uid=user_id)
            return dialog

    async def save_exchange(self, user_id, prompt, answer, *, kind="demo"):
        async with self.engine.begin() as conn:
            row = await self._lock_preferences(conn, user_id)
            dialog = row["dialog_id"]
            if dialog is None:
                dialog = await self._insert_dialog(conn, user_id)
                await query(conn, "UPDATE preferences SET dialog_id=:dialog WHERE user_id=:uid", dialog=dialog, uid=user_id)
            await query(conn, """
                INSERT INTO messages(dialog_id, role, content, kind)
                VALUES (:dialog, 'user', :prompt, :kind), (:dialog, 'assistant', :answer, :kind)
            """, dialog=dialog, prompt=prompt, answer=answer, kind=kind)

    async def recent_prompts(self, user_id):
        async with self.engine.connect() as conn:
            return (await query(conn, """
                SELECT m.content, m.created_at FROM messages m
                JOIN dialogs d ON d.id=m.dialog_id WHERE d.user_id=:uid AND m.role='user'
                ORDER BY m.id DESC LIMIT 10
            """, uid=user_id)).mappings().all()

    async def clear_history(self, user_id):
        async with self.engine.begin() as conn:
            await self._lock_preferences(conn, user_id)
            await query(conn, "UPDATE preferences SET dialog_id=NULL WHERE user_id=:uid", uid=user_id)
            await query(conn, "DELETE FROM dialogs WHERE user_id=:uid", uid=user_id)

    async def select_model(self, user_id, slot):
        if slot not in ("primary", "gpt", "claude"):
            raise ValueError("Unknown model slot")
        async with self.engine.begin() as conn:
            row = await self._lock_preferences(conn, user_id)
            if row["model_slot"] == slot:
                return False
            dialog = await self._insert_dialog(conn, user_id)
            await query(conn, """
                UPDATE preferences SET model_slot=:slot, dialog_id=:dialog, ai_enabled=FALSE WHERE user_id=:uid
            """, slot=slot, dialog=dialog, uid=user_id)
            return True

    async def ai_context(self, user_id):
        async with self.engine.connect() as conn:
            rows = (await query(conn, """
                SELECT role, content FROM messages
                WHERE dialog_id=(SELECT dialog_id FROM preferences WHERE user_id=:uid) AND kind='ai'
                ORDER BY id DESC LIMIT 6
            """, uid=user_id)).mappings().all()
            return [{"role": row["role"], "content": row["content"][:3000]} for row in reversed(rows)]

    async def reserve_ai_attempt(self, user_id, *, total_limit=40, personal_limit=10):
        async with self.engine.begin() as conn:
            # At READ COMMITTED the next statement sees the previous lock owner's commit.
            await query(conn, "SELECT pg_advisory_xact_lock(CAST(:key AS BIGINT))", key=AI_QUOTA_LOCK)
            now = (await query(conn, "SELECT CAST(EXTRACT(EPOCH FROM clock_timestamp()) AS BIGINT)")).scalar_one()
            await query(conn, "DELETE FROM ai_attempts WHERE at<=:cutoff", cutoff=now-86400)
            total, personal, minute = (await query(conn, """
                SELECT COUNT(*), COUNT(*) FILTER (WHERE user_id=:uid),
                       COUNT(*) FILTER (WHERE at>:minute) FROM ai_attempts
            """, uid=user_id, minute=now-60)).one()
            if total >= total_limit or personal >= personal_limit or minute >= 15:
                return False
            await query(conn, "INSERT INTO ai_attempts(user_id, at) VALUES (:uid, :now)", uid=user_id, now=now)
            return True

    async def image_trial_used(self, *, allow_retry=False):
        async with self.engine.connect() as conn:
            used, retried = (await query(conn, """
                SELECT EXISTS(SELECT 1 FROM image_trial), EXISTS(SELECT 1 FROM image_retry)
            """)).one()
            return used and (not allow_retry or retried)

    async def reserve_image_trial(self, user_id, *, allow_retry=False):
        async with self.engine.begin() as conn:
            now = (await query(conn, "SELECT CAST(EXTRACT(EPOCH FROM clock_timestamp()) AS BIGINT)")).scalar_one()
            first = (await query(conn, """
                INSERT INTO image_trial(id,user_id,at) VALUES (1,:uid,:now)
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, uid=user_id, now=now)).scalar_one_or_none()
            if first is not None:
                return True
            if not allow_retry:
                return False
            return (await query(conn, """
                INSERT INTO image_retry(id,user_id,at) VALUES (1,:uid,:now)
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, uid=user_id, now=now)).scalar_one_or_none() is not None
