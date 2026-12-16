"""Support requests, admin-tunable settings, per-user spend-limit exemptions and one-shot daily alert latches.

Additive only: new tables, nothing existing is touched.
"""
from alembic import op

revision = "0028_support_limits_alerts"
down_revision = "0027_error_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS support_requests (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT,
            kind VARCHAR(32) NOT NULL,
            text TEXT NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'new',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_support_requests_status ON support_requests (status, created_at DESC)")
    op.execute("CREATE TABLE IF NOT EXISTS app_settings (key VARCHAR(64) PRIMARY KEY, value TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    op.execute("CREATE TABLE IF NOT EXISTS spend_limit_exempt (user_id BIGINT PRIMARY KEY, created_by BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    op.execute("CREATE TABLE IF NOT EXISTS daily_alerts (day DATE NOT NULL, kind VARCHAR(32) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (day, kind))")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
