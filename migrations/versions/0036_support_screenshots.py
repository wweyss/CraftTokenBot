"""Store the private screenshot key alongside its support message (additive)."""
from alembic import op

revision = "0036_support_screenshots"
down_revision = "0035_payment_legal_cryptobot"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE support_messages ADD COLUMN IF NOT EXISTS attachment_key TEXT")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
