"""Likes on trend cards: a counter on site_trends and one like per user and card.

Additive only: one column with a default and one new table; no existing data is touched."""
from alembic import op

revision = "0031_trend_likes"
down_revision = "0030_opus_slot_notifications"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS likes_count BIGINT NOT NULL DEFAULT 0")
    op.execute("CREATE TABLE IF NOT EXISTS site_trend_likes (trend_id BIGINT NOT NULL, user_id BIGINT NOT NULL, "
               "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (trend_id, user_id))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_site_trend_likes_user ON site_trend_likes (user_id)")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON site_trend_likes TO gptstudio_app;
            END IF;
        END $$""")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
