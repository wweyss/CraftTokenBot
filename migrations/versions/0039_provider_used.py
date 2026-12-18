"""Which provider really served a generation (primary or a fallback link): nullable `provider_used` on ledger and generation_jobs,
plus `provider_fallback` on generation_jobs (a fallback link served it).

Additive only: nullable columns and a partial index, no existing row is touched.
"""
from alembic import op

revision = "0039_provider_used"
down_revision = "0038_chat_job_price_exp"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE ledger ADD COLUMN IF NOT EXISTS provider_used VARCHAR(32)")
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS provider_used VARCHAR(32)")
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS provider_fallback BOOLEAN")
    op.execute("CREATE INDEX IF NOT EXISTS ix_jobs_provider_fallback ON generation_jobs (updated_at) WHERE provider_fallback")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
