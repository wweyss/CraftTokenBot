"""Daily OpenRouter price cache for the prompt enhancer (the app role gets read/insert/update rights only)."""
from alembic import op

revision = "0015_openrouter_price_cache"
down_revision = "0014_saved_prompts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS openrouter_price_cache (
            mode VARCHAR(24) PRIMARY KEY,
            model_id VARCHAR(120) NOT NULL,
            prompt_usd NUMERIC(20, 12) NOT NULL CHECK (prompt_usd > 0),
            completion_usd NUMERIC(20, 12) NOT NULL CHECK (completion_usd > 0),
            credits INTEGER NOT NULL CHECK (credits > 0),
            synced_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE ON openrouter_price_cache TO gptstudio_app;
            END IF;
        END
        $$;
    """)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
