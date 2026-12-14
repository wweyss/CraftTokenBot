"""Durable paid operations: reservation settle state, expiring-bonus split in reservations, DB-backed queue and video segment progress.

Additive only: new nullable / defaulted columns and one partial index. No data is rewritten or dropped."""
from alembic import op

revision = "0017_durable_operations"
down_revision = "0016_bonus_buckets"
branch_labels = None
depends_on = None


def upgrade():
    # ledger: a reservation row is settled exactly once ('captured' | 'refunded'); NULL / 'reserved' = still open.
    op.execute("ALTER TABLE ledger ADD COLUMN IF NOT EXISTS settle_state TEXT CHECK (settle_state IN ('reserved','captured','refunded'))")
    # the frozen split is kept on the reservation row itself, so ANY reservation (bot, Mini App, prompt helper) can be refunded
    # exactly after a crash. api_usd on an open reservation holds its estimated provider cost (budget accounting).
    for column in ("res_paid BIGINT", "res_bonus BIGINT", "res_bonus_exp BIGINT", "res_bonus_exp_at TIMESTAMPTZ"):
        op.execute(f"ALTER TABLE ledger ADD COLUMN IF NOT EXISTS {column}")
    op.execute("CREATE INDEX IF NOT EXISTS ledger_open_reservations ON ledger(created_at) WHERE settle_state = 'reserved'")
    # reservation split: how much of the frozen bonus was the expiring (promotional) part and when it expires.
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS reserved_bonus_exp BIGINT NOT NULL DEFAULT 0 CHECK (reserved_bonus_exp >= 0)")
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS reserved_bonus_exp_at TIMESTAMPTZ")
    # per-segment progress of long videos: [{"i":0,"key":"...","usd":0.5,"est":false,"request_id":"..."}]; stitch can be retried without AI.
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS progress JSONB NOT NULL DEFAULT '[]'::jsonb")
    op.execute("CREATE INDEX IF NOT EXISTS generation_jobs_queued ON generation_jobs(created_at) WHERE status = 'queued'")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
