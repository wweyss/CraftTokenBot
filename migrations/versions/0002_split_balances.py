"""Split wallet into paid_credits / bonus_credits; record actual API cost in ledger."""
from alembic import op

revision = "0002_split_balances"
down_revision = "0001_postgresql"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE wallets ADD COLUMN paid_credits BIGINT NOT NULL DEFAULT 0 CHECK (paid_credits >= 0)",
    "ALTER TABLE wallets ADD COLUMN bonus_credits BIGINT NOT NULL DEFAULT 0 CHECK (bonus_credits >= 0)",
    # Existing balances were non-monetary beta credits: treat them as bonus.
    "UPDATE wallets SET bonus_credits = balance",
    "ALTER TABLE wallets ADD CONSTRAINT wallet_total CHECK (balance = paid_credits + bonus_credits)",
    "ALTER TABLE ledger ADD COLUMN api_usd NUMERIC(14,8)",
    "ALTER TABLE ledger ADD COLUMN model TEXT",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
