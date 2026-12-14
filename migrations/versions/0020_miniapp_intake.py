"""Add durable Mini App intake state to the existing replay guard.

Additive only: legacy Telegram claims keep their original meaning.
"""
from alembic import op

revision = "0020_miniapp_intake"
down_revision = "0019_qwen_slots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE request_claims
          ADD COLUMN miniapp_state TEXT,
          ADD COLUMN miniapp_payload JSONB,
          ADD COLUMN miniapp_fingerprint TEXT,
          ADD COLUMN miniapp_updated_at TIMESTAMPTZ,
          ADD CONSTRAINT request_claims_miniapp_state_check CHECK (
            (miniapp_state IS NULL AND miniapp_payload IS NULL
              AND miniapp_fingerprint IS NULL AND miniapp_updated_at IS NULL)
            OR
            (miniapp_state IS NOT NULL
              AND miniapp_state IN ('queued','running','finished','uncertain','expired')
              AND miniapp_fingerprint IS NOT NULL AND miniapp_updated_at IS NOT NULL
              AND ((miniapp_state = 'queued' AND miniapp_payload IS NOT NULL)
                   OR (miniapp_state <> 'queued' AND miniapp_payload IS NULL)))
          )
    """)
    op.execute("""
        CREATE INDEX request_claims_miniapp_active_idx
        ON request_claims (miniapp_state, created_at)
        WHERE miniapp_state IN ('queued','running')
    """)
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
            GRANT UPDATE ON request_claims TO gptstudio_app;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("DROP INDEX request_claims_miniapp_active_idx")
    op.execute("""
        ALTER TABLE request_claims
          DROP CONSTRAINT request_claims_miniapp_state_check,
          DROP COLUMN miniapp_updated_at,
          DROP COLUMN miniapp_fingerprint,
          DROP COLUMN miniapp_payload,
          DROP COLUMN miniapp_state
    """)
