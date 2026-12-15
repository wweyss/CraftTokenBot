"""Trends publication and private share links for generation_jobs.

Additive only (no data is rewritten): trend_status ('none' by default), private_share_token (NULL by default, unique,
never part of any list query) and shared_by_ref_code (the author's referral code at the time of sharing).
"""
from alembic import op

revision = "0022_trends_and_private_share"
down_revision = "0021_more_text_slots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE generation_jobs
          ADD COLUMN trend_status TEXT NOT NULL DEFAULT 'none',
          ADD COLUMN private_share_token TEXT,
          ADD COLUMN shared_by_ref_code TEXT,
          ADD CONSTRAINT generation_jobs_trend_status_check CHECK (trend_status IN ('none','pending','approved','rejected'))
    """)
    op.execute("CREATE UNIQUE INDEX generation_jobs_private_share ON generation_jobs(private_share_token) WHERE private_share_token IS NOT NULL")
    op.execute("CREATE INDEX generation_jobs_trends ON generation_jobs(created_at DESC) WHERE trend_status = 'approved'")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
