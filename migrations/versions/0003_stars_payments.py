"""Telegram Stars payments: unique charge_id in the ledger for idempotent crediting."""
from alembic import op

revision = "0003_stars_payments"
down_revision = "0002_split_balances"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE ledger ADD COLUMN stars INTEGER",
    "ALTER TABLE ledger ADD COLUMN charge_id TEXT",
    "CREATE UNIQUE INDEX ledger_charge_id ON ledger(charge_id) WHERE charge_id IS NOT NULL",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
