"""Theme analytics, the free watermarked trial and the one-time Telegram-link bonus ledger.

Additive only: new tables, nothing existing is touched.
"""
from alembic import op

revision = "0029_themes_trial_link_bonus"
down_revision = "0028_support_limits_alerts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS theme_analytics (
            day DATE NOT NULL,
            theme VARCHAR(16) NOT NULL,
            views INTEGER NOT NULL DEFAULT 0,
            switches INTEGER NOT NULL DEFAULT 0,
            registrations INTEGER NOT NULL DEFAULT 0,
            paid_users INTEGER NOT NULL DEFAULT 0,
            revenue_rub NUMERIC(14, 2) NOT NULL DEFAULT 0,
            PRIMARY KEY (day, theme)
        )""")
    # one row per (day, anonymous visitor hash, theme): a view is counted once per visitor per day
    op.execute("""
        CREATE TABLE IF NOT EXISTS theme_view_seen (
            day DATE NOT NULL,
            visitor_hash CHAR(32) NOT NULL,
            theme VARCHAR(16) NOT NULL,
            PRIMARY KEY (day, visitor_hash, theme)
        )""")
    # the theme an account was using when it was first seen signed in (attribution of registrations / payments)
    op.execute("""
        CREATE TABLE IF NOT EXISTS user_themes (
            user_id BIGINT PRIMARY KEY,
            theme VARCHAR(16) NOT NULL,
            paid_counted BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    # one free watermarked image per real identity (provider:subject / telegram id) and a per-IP cap
    op.execute("""
        CREATE TABLE IF NOT EXISTS web_trials (
            user_id BIGINT PRIMARY KEY,
            identity_key VARCHAR(200) NOT NULL UNIQUE,
            ip_hash VARCHAR(64),
            job_id UUID,
            status VARCHAR(12) NOT NULL DEFAULT 'claimed',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_web_trials_ip ON web_trials (ip_hash, created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_web_trials_job ON web_trials (job_id)")
    # the Telegram-link bonus is paid once per telegram id, ever (unlink / relink cannot repeat it)
    op.execute("""
        CREATE TABLE IF NOT EXISTS telegram_link_bonus (
            telegram_id BIGINT PRIMARY KEY,
            user_id BIGINT NOT NULL,
            amount INTEGER NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
