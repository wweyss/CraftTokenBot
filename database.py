"""PostgreSQL-only storage for GPT Studio; async SQLAlchemy Core."""
import os
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SCHEMA_REVISION = "0008_web_platform"
# Mini App request ids are replay-protected for longer than any auth credential lives (initData / token: 1 h).
CLAIM_RETENTION_HOURS = 2
# Transaction-scoped lock shared by every bot process for the global AI quota.
AI_QUOTA_LOCK = 817263041
# Namespace for per-user locks: pg_advisory_xact_lock(AI_USER_LOCK_NS, hashtext(user_id)).
AI_USER_LOCK_NS = 817263042
WELCOME_BONUS = 50    # One-time welcome bonus (bonus_credits), claimed explicitly.
STARTER_CT = WELCOME_BONUS
REFERRAL_BONUS = 20   # Per side, paid after the invitee's first successful payment.
BONUS_TTL_DAYS = 30   # Lifetime of bonus_credits.


@dataclass(frozen=True)
class PaymentResult:
    """Outcome of credit_stars_payment; truthy only when the payment was credited now."""
    credited: bool
    referrer_id: int | None = None  # set when this payment triggered the referral reward

    def __bool__(self):
        return self.credited

    def __int__(self):
        return int(self.credited)

    def __radd__(self, other):  # lets sum(results) count credited payments like bools
        return other + int(self)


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

    async def ensure_user(self, user_id, username, referrer_id=None):
        """Register on first sight (0 credits) and return the live balance.
        referrer_id is stored only for a brand-new user and never overwritten or self-referencing."""
        async with self.engine.begin() as conn:
            inserted = (await query(conn, """
                INSERT INTO users(user_id, username, referrer_id)
                VALUES (:uid, :name, (SELECT user_id FROM users WHERE user_id=:ref AND user_id<>:uid))
                ON CONFLICT (user_id) DO NOTHING RETURNING user_id
            """, uid=user_id, name=username, ref=referrer_id)).scalar_one_or_none()
            if inserted is not None:
                await query(conn, "INSERT INTO wallets(user_id, balance) VALUES (:uid, 0)", uid=user_id)
            else:
                await query(conn, "UPDATE users SET username=:name WHERE user_id=:uid AND username IS DISTINCT FROM :name", uid=user_id, name=username)
            await query(conn, """
                INSERT INTO preferences(user_id) VALUES (:uid) ON CONFLICT (user_id) DO NOTHING
            """, uid=user_id)
            await self._expire_bonus(conn, user_id)
            return (await query(conn, "SELECT balance FROM wallets WHERE user_id=:uid", uid=user_id)).scalar_one()

    async def _expire_bonus(self, conn, user_id):
        """Burn bonus_credits whose 30-day lifetime is over and record it in the ledger. Returns burned amount."""
        burned = (await query(conn, """
            WITH old AS (
                SELECT user_id, bonus_credits FROM wallets
                WHERE user_id=:uid AND bonus_credits>0 AND bonus_expires_at IS NOT NULL AND bonus_expires_at<=now()
                FOR UPDATE
            )
            UPDATE wallets w SET bonus_credits=0, balance=w.balance-old.bonus_credits, bonus_expires_at=NULL
            FROM old WHERE w.user_id=old.user_id RETURNING old.bonus_credits
        """, uid=user_id)).scalar_one_or_none()
        if burned:
            await query(conn, "INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, :reason)",
                        uid=user_id, amount=-burned, reason="Сгорание бонусных кредитов (30 дней)")
        return burned or 0

    async def _grant_bonus(self, conn, user_id, amount, reason):
        """Add expiring bonus_credits (lifetime restarts at BONUS_TTL_DAYS) with a ledger row."""
        await self._expire_bonus(conn, user_id)
        await query(conn, """
            UPDATE wallets SET bonus_credits=bonus_credits+:a, balance=balance+:a,
                bonus_expires_at=now() + make_interval(days => :days)
            WHERE user_id=:uid
        """, a=amount, days=BONUS_TTL_DAYS, uid=user_id)
        await query(conn, "INSERT INTO ledger(user_id, amount, reason) VALUES (:uid, :amount, :reason)",
                    uid=user_id, amount=amount, reason=reason)

    async def welcome_bonus_claimed(self, user_id):
        async with self.engine.connect() as conn:
            return (await query(conn, "SELECT welcome_bonus_at IS NOT NULL FROM users WHERE user_id=:uid",
                                uid=user_id)).scalar_one_or_none() is True

    async def claim_welcome_bonus(self, user_id):
        """Grant WELCOME_BONUS exactly once per telegram_id. True = granted now."""
        async with self.engine.begin() as conn:
            claimed = (await query(conn, """
                UPDATE users SET welcome_bonus_at=now() WHERE user_id=:uid AND welcome_bonus_at IS NULL RETURNING user_id
            """, uid=user_id)).scalar_one_or_none()
            if claimed is None:
                return False
            await self._grant_bonus(conn, user_id, WELCOME_BONUS, "Приветственный бонус")
            return True

    async def bonus_expiry(self, user_id):
        """Expiry timestamp of the active bonus_credits, or None."""
        async with self.engine.connect() as conn:
            return (await query(conn, """
                SELECT bonus_expires_at FROM wallets WHERE user_id=:uid AND bonus_credits>0
            """, uid=user_id)).scalar_one_or_none()

    async def _spend(self, conn, user_id, amount, paid_only):
        """Debit bonus first, then paid (paid only for premium). Returns (paid, bonus) or None."""
        await self._expire_bonus(conn, user_id)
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
        Truthy PaymentResult = credited now; falsy = duplicate charge_id (or unknown user).
        The first payment of a referred user also pays REFERRAL_BONUS to both sides (result.referrer_id)."""
        if not charge_id or not isinstance(credits, int) or credits <= 0:
            raise ValueError("charge_id and positive credits are required")
        async with self.engine.begin() as conn:
            # The unique index makes the ledger row the idempotency guard; wallet moves only if it was inserted.
            wallet = (await query(conn, "SELECT 1 FROM wallets WHERE user_id=:uid FOR UPDATE", uid=user_id)).scalar_one_or_none()
            if wallet is None:
                return PaymentResult(False)
            inserted = (await query(conn, """
                INSERT INTO ledger(user_id, amount, reason, stars, charge_id)
                VALUES (:uid, :amount, :reason, :stars, :charge)
                ON CONFLICT (charge_id) WHERE charge_id IS NOT NULL DO NOTHING RETURNING id
            """, uid=user_id, amount=credits, stars=stars, charge=charge_id,
                reason=f"Пополнение Telegram Stars: {stars} ⭐ (charge {charge_id})")).scalar_one_or_none()
            if inserted is None:
                return PaymentResult(False)
            await query(conn, """
                UPDATE wallets SET paid_credits=paid_credits+:a, balance=balance+:a WHERE user_id=:uid
            """, a=credits, uid=user_id)
            referrer = (await query(conn, """
                UPDATE users SET referral_rewarded_at=now()
                WHERE user_id=:uid AND referrer_id IS NOT NULL AND referral_rewarded_at IS NULL RETURNING referrer_id
            """, uid=user_id)).scalar_one_or_none()
            if referrer is not None:
                await self._grant_bonus(conn, referrer, REFERRAL_BONUS, f"Бонус за приглашённого друга (ID {user_id})")
                await self._grant_bonus(conn, user_id, REFERRAL_BONUS, "Бонус за первую оплату по приглашению")
            return PaymentResult(True, referrer)

    async def balances(self, user_id):
        async with self.engine.begin() as conn:
            await self._expire_bonus(conn, user_id)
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

    async def capture_credits(self, user_id, reservation, final, reason, *, api_usd=None, model=None, paid_only=False,
                              api_estimated=False):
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
                UPDATE ledger SET amount=:amount, reason=:reason, api_usd=:api, model=:model, api_usd_estimated=:est
                WHERE id=:id AND user_id=:uid
            """, amount=-charged, reason=reason, api=api_usd, model=model, est=bool(api_estimated), id=reservation.ledger_id, uid=user_id)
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
        from models_catalog import TEXT_BY_KEY
        if slot not in TEXT_BY_KEY:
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

    async def claim_request(self, user_id, request_id) -> bool:
        """True only for the first claim of this (user, request id); durable across restarts and Redis loss."""
        async with self.engine.begin() as conn:
            await query(conn, "DELETE FROM request_claims WHERE created_at < now() - make_interval(hours => :h)",
                        h=CLAIM_RETENTION_HOURS)
            row = (await query(conn, """
                INSERT INTO request_claims(user_id, request_id) VALUES (:uid, :rid)
                ON CONFLICT DO NOTHING RETURNING 1
            """, uid=user_id, rid=request_id)).first()
            return row is not None

    async def ai_history(self, user_id, limit=200):
        """Chronological AI turns of the current dialog (newest `limit`), with the id of the last one."""
        async with self.engine.connect() as conn:
            rows = (await query(conn, """
                SELECT id, role, content, created_at FROM messages
                WHERE dialog_id=(SELECT dialog_id FROM preferences WHERE user_id=:uid) AND kind='ai'
                ORDER BY id DESC LIMIT :lim
            """, uid=user_id, lim=limit)).mappings().all()
            return [dict(row) for row in reversed(rows)]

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

    async def admin_stats(self):
        """Aggregates for /stats: payments (Stars/credits), real API_USD, active bonus liability."""
        async with self.engine.connect() as conn:
            ledger = (await query(conn, """
                SELECT
                  COALESCE(SUM(stars) FILTER (WHERE charge_id IS NOT NULL), 0) AS stars_all,
                  COALESCE(SUM(amount) FILTER (WHERE charge_id IS NOT NULL), 0) AS sold_all,
                  COALESCE(SUM(stars) FILTER (WHERE charge_id IS NOT NULL AND created_at > now() - interval '24 hours'), 0) AS stars_24h,
                  COALESCE(SUM(amount) FILTER (WHERE charge_id IS NOT NULL AND created_at > now() - interval '24 hours'), 0) AS sold_24h,
                  COALESCE(SUM(api_usd), 0) AS api_usd_all,
                  COALESCE(SUM(api_usd) FILTER (WHERE created_at > now() - interval '24 hours'), 0) AS api_usd_24h,
                  COALESCE(SUM(api_usd) FILTER (WHERE api_usd_estimated), 0) AS api_usd_est_all,
                  COALESCE(SUM(api_usd) FILTER (WHERE api_usd_estimated AND created_at > now() - interval '24 hours'), 0) AS api_usd_est_24h
                FROM ledger
            """)).mappings().one()
            wallets = (await query(conn, """
                SELECT (SELECT COUNT(*) FROM users) AS users,
                       COALESCE(SUM(bonus_credits), 0) AS bonus_credits,
                       COUNT(*) AS bonus_holders
                FROM wallets WHERE bonus_credits>0 AND (bonus_expires_at IS NULL OR bonus_expires_at>now())
            """)).mappings().one()
            return {**ledger, **wallets}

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

    # ------------------------------------------------------------------ Sprint 6: web accounts, sessions, OTP, history
    async def _new_web_account(self, conn, display_name):
        """Account without Telegram: id from web_account_seq (above the Telegram id range). Never gets the welcome bonus
        (welcome_bonus_at is pre-set), so signing in through more methods cannot multiply it. users+wallet+preferences are atomic."""
        uid = (await query(conn, "SELECT nextval('web_account_seq')")).scalar_one()
        await query(conn, "INSERT INTO users(user_id, display_name, welcome_bonus_at) VALUES (:uid, :name, now())",
                    uid=uid, name=display_name[:80] if display_name else None)
        await query(conn, "INSERT INTO wallets(user_id, balance) VALUES (:uid, 0)", uid=uid)
        await query(conn, "INSERT INTO preferences(user_id) VALUES (:uid)", uid=uid)
        return uid

    async def login_identity(self, provider, subject, display_name=None):
        """Account id for a verified (provider, subject); creates account + identity atomically on first sight.
        Never merges by e-mail: a different provider means a different account until an explicit, two-sided link."""
        if provider not in ("email", "yandex") or not subject:
            raise ValueError("Unsupported identity provider")
        async with self.engine.begin() as conn:
            found = (await query(conn, "SELECT user_id FROM auth_identities WHERE provider=:p AND provider_subject=:s",
                                 p=provider, s=subject)).scalar_one_or_none()
            if found is not None:
                return found
            await query(conn, "SELECT pg_advisory_xact_lock(CAST(:ns AS INTEGER), hashtext(:key))",
                        ns=AI_USER_LOCK_NS + 1, key=f"{provider}:{subject}")
            found = (await query(conn, "SELECT user_id FROM auth_identities WHERE provider=:p AND provider_subject=:s",
                                 p=provider, s=subject)).scalar_one_or_none()
            if found is not None:
                return found
            uid = await self._new_web_account(conn, display_name)
            await query(conn, "INSERT INTO auth_identities(user_id, provider, provider_subject) VALUES (:uid, :p, :s)",
                        uid=uid, p=provider, s=subject)
            return uid

    async def create_session(self, user_id, token_hash, ttl_seconds):
        async with self.engine.begin() as conn:
            await query(conn, "DELETE FROM web_sessions WHERE expires_at < now() - interval '1 day'")
            await query(conn, """
                INSERT INTO web_sessions(user_id, token_hash, expires_at) VALUES (:uid, :h, now() + make_interval(secs => :ttl))
            """, uid=user_id, h=token_hash, ttl=int(ttl_seconds))

    async def session_user(self, token_hash):
        """Account id of a live (not revoked, not expired) session, else None."""
        async with self.engine.connect() as conn:
            return (await query(conn, """
                SELECT user_id FROM web_sessions WHERE token_hash=:h AND revoked_at IS NULL AND expires_at > now()
            """, h=token_hash)).scalar_one_or_none()

    async def revoke_session(self, token_hash):
        async with self.engine.begin() as conn:
            await query(conn, "UPDATE web_sessions SET revoked_at=now() WHERE token_hash=:h AND revoked_at IS NULL", h=token_hash)

    async def revoke_user_sessions(self, user_id):
        async with self.engine.begin() as conn:
            await query(conn, "UPDATE web_sessions SET revoked_at=now() WHERE user_id=:uid AND revoked_at IS NULL", uid=user_id)

    async def issue_otp(self, subject_hash, code_hmac, ip_hash, *, ttl=300, cooldown=60, per_hour=5, per_ip_hour=20):
        """Store a fresh code. 'ok' | 'cooldown' | 'limited'. Rate limits per subject and per IP; an older code is invalidated."""
        async with self.engine.begin() as conn:
            await query(conn, "SELECT pg_advisory_xact_lock(CAST(:ns AS INTEGER), hashtext(:key))",
                        ns=AI_USER_LOCK_NS + 2, key=subject_hash)
            await query(conn, "DELETE FROM auth_challenges WHERE created_at < now() - interval '1 day'")
            recent, hourly = (await query(conn, """
                SELECT COUNT(*) FILTER (WHERE created_at > now() - make_interval(secs => :cd)),
                       COUNT(*) FILTER (WHERE created_at > now() - interval '1 hour')
                FROM auth_challenges WHERE kind='email_otp' AND subject_hash=:s
            """, cd=cooldown, s=subject_hash)).one()
            if recent:
                return "cooldown"
            by_ip = (await query(conn, """
                SELECT COUNT(*) FROM auth_challenges WHERE ip_hash=:ip AND created_at > now() - interval '1 hour'
            """, ip=ip_hash)).scalar_one() if ip_hash else 0
            if hourly >= per_hour or by_ip >= per_ip_hour:
                return "limited"
            await query(conn, "UPDATE auth_challenges SET consumed_at=now() WHERE kind='email_otp' AND subject_hash=:s AND consumed_at IS NULL",
                        s=subject_hash)
            await query(conn, """
                INSERT INTO auth_challenges(kind, subject_hash, code_hmac, ip_hash, expires_at)
                VALUES ('email_otp', :s, :c, :ip, now() + make_interval(secs => :ttl))
            """, s=subject_hash, c=code_hmac, ip=ip_hash, ttl=ttl)
            return "ok"

    async def consume_otp(self, subject_hash, code_hmac, *, max_attempts=5):
        """True only for the right, unexpired code, once. Wrong guesses count; after max_attempts the code is dead."""
        import hmac as _hmac
        async with self.engine.begin() as conn:
            row = (await query(conn, """
                SELECT id, code_hmac, attempts FROM auth_challenges
                WHERE kind='email_otp' AND subject_hash=:s AND consumed_at IS NULL AND expires_at > now()
                ORDER BY id DESC LIMIT 1 FOR UPDATE
            """, s=subject_hash)).mappings().one_or_none()
            if row is None or row["attempts"] >= max_attempts:
                return False
            if _hmac.compare_digest(row["code_hmac"], code_hmac):
                await query(conn, "UPDATE auth_challenges SET consumed_at=now(), attempts=attempts+1 WHERE id=:id", id=row["id"])
                return True
            await query(conn, "UPDATE auth_challenges SET attempts=attempts+1 WHERE id=:id", id=row["id"])
            return False

    async def link_telegram(self, user_id, telegram_id):
        """Attach a bot-verified Telegram id to a web-only account. 'linked' | 'already' | 'conflict'.
        'conflict' = that Telegram already owns another account/wallet: nothing is overwritten and nothing is merged
        automatically (manual procedure in deploy/web-platform.md)."""
        async with self.engine.begin() as conn:
            await query(conn, "SELECT pg_advisory_xact_lock(CAST(:ns AS INTEGER), hashtext(:key))",
                        ns=AI_USER_LOCK_NS + 3, key=str(telegram_id))
            owner = (await query(conn, "SELECT user_id FROM auth_identities WHERE provider='telegram' AND provider_subject=:s",
                                 s=str(telegram_id))).scalar_one_or_none()
            if owner == user_id:
                return "already"
            mine = (await query(conn, "SELECT telegram_id FROM users WHERE user_id=:uid FOR UPDATE", uid=user_id)).scalar_one_or_none()
            if owner is not None or mine is not None:
                return "conflict"
            await query(conn, "UPDATE users SET telegram_id=:t WHERE user_id=:uid", t=telegram_id, uid=user_id)
            await query(conn, "INSERT INTO auth_identities(user_id, provider, provider_subject) VALUES (:uid, 'telegram', :s)",
                        uid=user_id, s=str(telegram_id))
            return "linked"

    async def account_profile(self, user_id):
        async with self.engine.connect() as conn:
            user = (await query(conn, "SELECT display_name, username, telegram_id FROM users WHERE user_id=:uid", uid=user_id)).mappings().one_or_none()
            if user is None:
                return None
            ids = (await query(conn, "SELECT provider FROM auth_identities WHERE user_id=:uid ORDER BY provider", uid=user_id)).scalars().all()
        balances = await self.balances(user_id) or {"paid_credits": 0, "bonus_credits": 0, "balance": 0}
        return {"name": user["display_name"] or user["username"], "telegram_linked": user["telegram_id"] is not None,
                "providers": list(ids), "paid": balances["paid_credits"], "bonus": balances["bonus_credits"], "balance": balances["balance"]}

    HISTORY_COLUMNS = "id, action, model_slot, actual_model, prompt, status, charged_credits, refunded, result, error, created_at"

    async def list_generations(self, user_id, limit=20, cursor=None):
        """Newest first, only this account. cursor = (created_at ISO, id) of the last row of the previous page."""
        limit = max(1, min(int(limit), 50))
        where, params = "user_id=:uid", {"uid": user_id, "lim": limit + 1}
        if cursor:
            where += " AND (created_at, id) < (CAST(:c AS TIMESTAMPTZ), CAST(:i AS UUID))"
            params.update(c=cursor[0], i=cursor[1])
        async with self.engine.connect() as conn:
            rows = (await query(conn, f"SELECT {self.HISTORY_COLUMNS} FROM generation_jobs WHERE {where} "
                                      "ORDER BY created_at DESC, id DESC LIMIT :lim", **params)).mappings().all()
        return [dict(r) for r in rows[:limit]], len(rows) > limit

    async def get_generation(self, user_id, generation_id):
        """One job of THIS account (a foreign or malformed id is simply None -> 404)."""
        import uuid
        try:
            uuid.UUID(str(generation_id))
        except ValueError:
            return None
        async with self.engine.connect() as conn:
            row = (await query(conn, f"SELECT {self.HISTORY_COLUMNS} FROM generation_jobs WHERE user_id=:uid AND id=CAST(:id AS UUID)",
                               uid=user_id, id=str(generation_id))).mappings().one_or_none()
        return dict(row) if row else None
