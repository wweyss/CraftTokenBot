"""Add isolated marketing tables with least-privilege app grants.

marketing.schema is frozen for this revision; later changes require a new
Alembic revision. No existing balances, identities or operations are changed.
"""
from alembic import op
from marketing.schema import STATEMENTS, GRANTS

revision = "0040_marketing_p0"
down_revision = "0039_provider_used"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE ledger ADD COLUMN settled_paid_credits BIGINT CHECK (settled_paid_credits >= 0)")
    op.execute("ALTER TABLE ledger ADD COLUMN settled_at TIMESTAMPTZ")
    for statement in (*STATEMENTS, GRANTS):
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
