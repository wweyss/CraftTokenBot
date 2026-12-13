"""History retention: per-user period plus soft-hide columns (soft-hide only, no row removal)."""
from alembic import op

revision = "0012_history_retention"
down_revision = "0011_message_model"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS history_retention VARCHAR(16) NOT NULL DEFAULT '30d'")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_history_retention_check")
    op.execute("ALTER TABLE users ADD CONSTRAINT users_history_retention_check "
               "CHECK (history_retention IN ('1h','24h','7d','30d'))")
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS hidden_at TIMESTAMPTZ")
    op.execute("ALTER TABLE dialogs ADD COLUMN IF NOT EXISTS hidden_at TIMESTAMPTZ")
    op.execute("CREATE INDEX IF NOT EXISTS ix_generation_jobs_visible ON generation_jobs (user_id, created_at DESC) WHERE hidden_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_dialogs_visible ON dialogs (user_id) WHERE hidden_at IS NULL")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
