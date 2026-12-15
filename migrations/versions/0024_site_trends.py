"""Admin-managed trend cards: «Летающие карточки» of the landing hero and the «Тренды» catalog (photo, before/after pair, video).

Additive only: a new table, no existing data is touched. Media files live in private storage under <storage>/site (keys, never URLs).
The app role gets SELECT/INSERT/UPDATE/DELETE (admin edit and remove).
"""
from alembic import op

revision = "0024_site_trends"
down_revision = "0023_search_text_slots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS site_trends (
            id BIGSERIAL PRIMARY KEY,
            placement VARCHAR(8) NOT NULL CHECK (placement IN ('hero','trend')),
            kind VARCHAR(14) NOT NULL CHECK (kind IN ('image','video','before_after')),
            title VARCHAR(80) NOT NULL,
            badge VARCHAR(30) NOT NULL DEFAULT '',
            category VARCHAR(40) NOT NULL DEFAULT '',
            description VARCHAR(400) NOT NULL DEFAULT '',
            prompt VARCHAR(1500) NOT NULL DEFAULT '',
            model VARCHAR(60) NOT NULL DEFAULT '',
            official BOOLEAN NOT NULL DEFAULT FALSE,
            media_key TEXT NOT NULL,
            media_mime VARCHAR(20) NOT NULL,
            before_key TEXT,
            before_mime VARCHAR(20),
            sort_order INTEGER NOT NULL DEFAULT 0,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            created_by BIGINT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_site_trends_place ON site_trends (placement, enabled, sort_order, id)")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON site_trends TO gptstudio_app;
                GRANT USAGE, SELECT ON SEQUENCE site_trends_id_seq TO gptstudio_app;
            END IF;
        END
        $$;
    """)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
