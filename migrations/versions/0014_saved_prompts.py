"""Personal prompt library: saved_prompts (soft-archive only; the app role gets read/insert/update rights)."""
from alembic import op

revision = "0014_saved_prompts"
down_revision = "0013_grant_hidden_at_privileges"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS saved_prompts (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(user_id),
            title VARCHAR(120) NOT NULL,
            category VARCHAR(24) NOT NULL CHECK (category IN ('chat','image','video','photo_editor')),
            prompt_text TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            deleted_at TIMESTAMPTZ
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_saved_prompts_user ON saved_prompts (user_id, deleted_at, created_at DESC)")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE ON saved_prompts TO gptstudio_app;
                GRANT USAGE, SELECT ON SEQUENCE saved_prompts_id_seq TO gptstudio_app;
            END IF;
        END
        $$;
    """)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
