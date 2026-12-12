"""Sprint 4: one-time welcome bonus, 30-day bonus expiry and referral tracking."""
from alembic import op

revision = "0005_antifraud_referrals"
down_revision = "0004_model_slots"
branch_labels = None
depends_on = None

STATEMENTS = (
    # Welcome bonus: claimed at most once per Telegram ID (users.user_id is the primary key).
    "ALTER TABLE users ADD COLUMN welcome_bonus_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN referrer_id BIGINT REFERENCES users(user_id) CHECK (referrer_id IS NULL OR referrer_id <> user_id)",
    "ALTER TABLE users ADD COLUMN referral_rewarded_at TIMESTAMPTZ",
    "ALTER TABLE wallets ADD COLUMN bonus_expires_at TIMESTAMPTZ",
    # Everyone registered before Sprint 4 already received the automatic 50-credit bonus.
    "UPDATE users SET welcome_bonus_at = created_at",
    # Existing bonus balances get a fresh 30-day lifetime from the migration moment.
    "UPDATE wallets SET bonus_expires_at = now() + interval '30 days' WHERE bonus_credits > 0",
    "CREATE INDEX users_referrer ON users(referrer_id) WHERE referrer_id IS NOT NULL",
    "CREATE INDEX wallets_bonus_expiry ON wallets(bonus_expires_at) WHERE bonus_credits > 0",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
