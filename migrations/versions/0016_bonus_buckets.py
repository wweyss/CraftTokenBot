"""Split bonus_credits into permanent (welcome / gift) and expiring (promotional, 30 days) parts."""
from alembic import op

revision = "0016_bonus_buckets"
down_revision = "0015_openrouter_price_cache"
branch_labels = None
depends_on = None


def upgrade():
    # Existing bonuses were all granted with a 30-day lifetime: they stay expiring, nothing is extended or burned here.
    op.execute("ALTER TABLE wallets ADD COLUMN bonus_expiring_credits BIGINT NOT NULL DEFAULT 0 CHECK (bonus_expiring_credits >= 0)")
    op.execute("UPDATE wallets SET bonus_expiring_credits = bonus_credits WHERE bonus_credits > 0 AND bonus_expires_at IS NOT NULL")
    op.execute("ALTER TABLE wallets ADD CONSTRAINT wallet_expiring_within_bonus CHECK (bonus_expiring_credits <= bonus_credits)")
    op.execute("CREATE INDEX IF NOT EXISTS ledger_created_at ON ledger(created_at)")  # rolling-hour anti-abuse sums


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
