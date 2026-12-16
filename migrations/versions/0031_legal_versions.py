"""Preserve the terms offered at invoice time. Paid intents already carry paid_at."""
from alembic import op

revision = "0031_legal_versions"
down_revision = "0030_opus_slot_notifications"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE legal_versions (
        digest CHAR(64) PRIMARY KEY,
        snapshot JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    op.execute("ALTER TABLE payment_intents ADD COLUMN legal_digest CHAR(64) REFERENCES legal_versions(digest)")


def downgrade():
    op.execute("ALTER TABLE payment_intents DROP COLUMN legal_digest")
    op.execute("DROP TABLE legal_versions")
