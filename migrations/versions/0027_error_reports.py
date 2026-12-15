"""Complaints about failed generations («⚑ Пожаловаться на ошибку») live in their own table, shown in the admin panel.

Additive: new tables / one column with a default, no existing data touched. One complaint per job (repeat clicks are idempotent).
"""
from alembic import op

revision = "0027_error_reports"
down_revision = "0026_unified_trends_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS error_reports (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            job_id UUID NOT NULL,
            model_slot VARCHAR(64) NOT NULL DEFAULT '',
            raw_error TEXT NOT NULL DEFAULT '',
            prompt TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at TIMESTAMPTZ,
            resolved_by BIGINT
        )""")
    # «⭐ N» on a trend card: how many different signed-in users took the card as a base (one per user and card)
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS uses BIGINT NOT NULL DEFAULT 0")
    op.execute("CREATE TABLE IF NOT EXISTS site_trend_uses (trend_id BIGINT NOT NULL, user_id BIGINT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (trend_id, user_id))")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_error_reports_job ON error_reports (job_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_error_reports_open ON error_reports (created_at DESC) WHERE resolved_at IS NULL")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
