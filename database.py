"""PostgreSQL-only storage for GPT Studio; async SQLAlchemy Core."""
import os
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SCHEMA_REVISION = "0004_model_slots"
# Transaction-scoped lock shared by every bot process for the global AI quota.
AI_QUOTA_LOCK = 817263041
# Namespace for per-user locks: pg_advisory_xact_lock(AI_USER_LOCK_NS, hashtext(user_id)).
AI_USER_LOCK_NS = 817263042
STARTER_CT = 50  # Welcome bonus, stored as bonus_credits.


@dataclass(frozen=True)
class Reservation:
    """Credits frozen before an API call: ledger row plus the split they were taken from."""
    ledger_id: int
    paid: int
    bonus: int

    @property
    def total(self):
        return self.paid + self.bonus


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
                await query(conn, "INSERT INTO wallets(user_id, balance, bonus_credits) VALUES (:uid, :amount, :amount)",
                            uid=user_id, amount=STARTER_CT)
                await query(conn, """
                    INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, 'Стартовый бонус')
                """, uid=user_id, amount=STARTER_CT)
            else:
                await query(conn, "UPDATE users SET username=:name WHERE user_id=:uid AND username IS DISTINCT FROM :name", uid=user_id, name=username)
            await query(conn, """
                INSERT INTO preferences(user_id) VALUES (:uid) ON CONFLICT (user_id) DO NOTHING
            """, uid=user_id)
            return (await query(conn, "SELECT balance FROM wallets WHERE user_id=:uid", uid=user_id)).scalar_one()

    async def _spend(self, conn, user_id, amount, paid_only):
        """Debit bonus first, then paid (paid only for premium). Returns (paid, bonus) or None."""
        row = (await query(conn, "SELECT paid_credits, bonus_credits FROM wallets WHERE user_id=:uid FOR UPDATE",
                           uid=user_id)).one_or_none()
        if row is None:
            return None
        paid_have, bonus_have = row
        bonus = 0 if paid_only else min(bonus_have, amount)
        paid = amount - bonus
        if paid > paid_have:
            return None
        await query(conn, """
            UPDATE wallets SET paid_credits=paid_credits-:p, bonus_credits=bonus_credits-:b, balance=balance-:t
            WHERE user_id=:uid
        """, p=paid, b=bonus, t=amount, uid=user_id)
        return paid, bonus

    async def change_balance(self, user_id, amount, reason, *, paid_only=False):
        """Credit (amount>0 -> paid_credits) or debit (bonus first, then paid)."""
        if not isinstance(amount, int) or isinstance(amount, bool) or amount == 0:
            return False
        async with self.engine.begin() as conn:
            if amount > 0:
                ok = (await query(conn, """
                    UPDATE wallets SET paid_credits=paid_credits+:a, balance=balance+:a
                    WHERE user_id=:uid RETURNING user_id
                """, a=amount, uid=user_id)).scalar_one_or_none() is not None
            else:
                ok = await self._spend(conn, user_id, -amount, paid_only) is not None
            if ok:
                await query(conn, "INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, :reason)",
                            uid=user_id, amount=amount, reason=reason)
            return ok

    async def credit_stars_payment(self, user_id, credits, stars, charge_id):
        """Credit paid_credits for a Stars payment exactly once per charge_id.
        True = credited now; False = duplicate charge_id (or unknown user)."""
        if not charge_id or not isinstance(credits, int) or credits <= 0:
            raise ValueError("charge_id and positive credits are required")
        async with self.engine.begin() as conn:
            # The unique index makes the ledger row the idempotency guard; wallet moves only if it was inserted.
            wallet = (await query(conn, "SELECT 1 FROM wallets WHERE user_id=:uid FOR UPDATE", uid=user_id)).scalar_one_or_none()
            if wallet is None:
                return False
            inserted = (await query(conn, """
                INSERT INTO ledger(user_id, amount, reason, stars, charge_id)
                VALUES (:uid, :amount, :reason, :stars, :charge)
                ON CONFLICT (charge_id) WHERE charge_id IS NOT NULL DO NOTHING RETURNING id
            """, uid=user_id, amount=credits, stars=stars, charge=charge_id,
                reason=f"Пополнение Telegram Stars: {stars} ⭐ (charge {charge_id})")).scalar_one_or_none()
            if inserted is None:
                return False
            await query(conn, """
                UPDATE wallets SET paid_credits=paid_credits+:a, balance=balance+:a WHERE user_id=:uid
            """, a=credits, uid=user_id)
            return True

    async def balances(self, user_id):
        async with self.engine.connect() as conn:
            row = (await query(conn, "SELECT paid_credits, bonus_credits, balance FROM wallets WHERE user_id=:uid",
                               uid=user_id)).mappings().one_or_none()
            return dict(row) if row else None

    async def reserve_credits(self, user_id, amount, reason, *, paid_only=False):
        """Freeze `amount` credits before the API call. None if the allowed balance is too small."""
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValueError("amount must be a positive int")
        async with self.engine.begin() as conn:
            split = await self._spend(conn, user_id, amount, paid_only)
            if split is None:
                return None
            ledger_id = (await query(conn, """
                INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, :reason) RETURNING id
            """, uid=user_id, amount=-amount, reason=f"Резерв: {reason}")).scalar_one()
            return Reservation(ledger_id, *split)

    async def capture_credits(self, user_id, reservation, final, reason, *, api_usd=None, model=None, paid_only=False):
        """Settle a reservation at `final` credits: return the unused rest or charge the shortfall
        (capped by what the allowed balance still holds). Records the real API_USD. Returns charged amount."""
        if not isinstance(final, int) or isinstance(final, bool) or final <= 0:
            raise ValueError("final must be a positive int")
        async with self.engine.begin() as conn:
            charged = final
            if final < reservation.total:
                back = reservation.total - final
                back_paid = min(reservation.paid, back)  # restore paid first: bonus is spent first
                await query(conn, """
                    UPDATE wallets SET paid_credits=paid_credits+:p, bonus_credits=bonus_credits+:b, balance=balance+:t
                    WHERE user_id=:uid
                """, p=back_paid, b=back - back_paid, t=back, uid=user_id)
            elif final > reservation.total:
                extra = final - reservation.total
                while extra and await self._spend(conn, user_id, extra, paid_only) is None:
                    extra -= 1  # never fail a delivered answer: charge what is available
                charged = reservation.total + extra
            await query(conn, """
                UPDATE ledger SET amount=:amount, reason=:reason, api_usd=:api, model=:model WHERE id=:id AND user_id=:uid
            """, amount=-charged, reason=reason, api=api_usd, model=model, id=reservation.ledger_id, uid=user_id)
            return charged

    async def refund_credits(self, user_id, reservation, reason):
        """Return a whole reservation to the exact balances it was taken from."""
        async with self.engine.begin() as conn:
            await query(conn, """
                UPDATE wallets SET paid_credits=paid_credits+:p, bonus_credits=bonus_credits+:b, balance=balance+:t
                WHERE user_id=:uid
            """, p=reservation.paid, b=reservation.bonus, t=reservation.total, uid=user_id)
            await query(conn, "INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, :reason)",
                        uid=user_id, amount=reservation.total, reason=reason)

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
        if slot not in ("primary", "gemini", "r1", "gpt4o", "claude"):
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
            # Per-user lock (two-key form never collides with the global one-key lock).
            await query(conn, "SELECT pg_advisory_xact_lock(CAST(:ns AS INTEGER), hashtext(CAST(:uid AS TEXT)))",
                        ns=AI_USER_LOCK_NS, uid=str(user_id))
            now = (await query(conn, "SELECT CAST(EXTRACT(EPOCH FROM clock_timestamp()) AS BIGINT)")).scalar_one()
            await query(conn, "DELETE FROM ai_attempts WHERE user_id=:uid AND at<=:cutoff",
                        uid=user_id, cutoff=now-86400)
            personal = (await query(conn, "SELECT COUNT(*) FROM ai_attempts WHERE user_id=:uid",
                                    uid=user_id)).scalar_one()
            if personal >= personal_limit:
                return None  # rejected without waiting on the global lock
            # Global cap needs one serialization point; held only for count+insert+commit.
            await query(conn, "SELECT pg_advisory_xact_lock(CAST(:key AS BIGINT))", key=AI_QUOTA_LOCK)
            total, minute = (await query(conn, """
                SELECT COUNT(*) FILTER (WHERE at>:day), COUNT(*) FILTER (WHERE at>:minute)
                FROM ai_attempts
            """, day=now-86400, minute=now-60)).one()
            if total >= total_limit or minute >= 15:
                return None
            return (await query(conn, """
                INSERT INTO ai_attempts(user_id, at) VALUES (:uid, :now) RETURNING id
            """, uid=user_id, now=now)).scalar_one()

    async def release_ai_attempt(self, attempt_id):
        """Refund a reserved attempt after an upstream failure (A-05)."""
        async with self.engine.begin() as conn:
            await query(conn, "DELETE FROM ai_attempts WHERE id=:id", id=attempt_id)

    async def release_image_trial(self, user_id):
        """Refund the image attempt after an upstream failure: newest reservation first."""
        async with self.engine.begin() as conn:
            retry = (await query(conn, "DELETE FROM image_retry WHERE id=1 AND user_id=:uid RETURNING id",
                                 uid=user_id)).scalar_one_or_none()
            if retry is None:
                await query(conn, "DELETE FROM image_trial WHERE id=1 AND user_id=:uid", uid=user_id)

    async def admin_credit(self, admin_id, user_id, amount):
        """Credit with a mandatory ledger entry naming the admin; False if user is unknown."""
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValueError("amount must be a positive int")
        return await self.change_balance(user_id, amount, f"Начисление администратора (admin {admin_id})")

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
