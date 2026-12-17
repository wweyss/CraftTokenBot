"""Retain provider explanations on new assistant messages only."""
from alembic import op

revision = "0032_message_reasoning"
down_revision = "0031_trend_likes"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS reasoning TEXT")


def downgrade():
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS reasoning")
