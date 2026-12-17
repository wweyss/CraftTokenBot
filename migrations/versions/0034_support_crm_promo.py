"""Support CRM (ticket context, replies thread, AI triage), provider-discount state and real reasoning capabilities per model.

Additive only: new nullable columns / new tables; no existing data is touched.
"""
from alembic import op

revision = "0034_support_crm_promo"
down_revision = "0033_credit_scale_x5"
branch_labels = None
depends_on = None


def upgrade():
    for column in ("job_id UUID", "task_id TEXT", "message_id TEXT", "model_slot VARCHAR(64)", "cost_credits BIGINT",
                   "admin_reply TEXT", "replied_at TIMESTAMPTZ", "replied_by BIGINT", "ai_category VARCHAR(16)",
                   "ai_needs_human BOOLEAN", "ai_draft TEXT", "ai_replied BOOLEAN NOT NULL DEFAULT FALSE", "resolved_at TIMESTAMPTZ"):
        op.execute(f"ALTER TABLE support_requests ADD COLUMN IF NOT EXISTS {column}")
    op.execute("""
        CREATE TABLE IF NOT EXISTS support_messages (
            id BIGSERIAL PRIMARY KEY,
            request_id BIGINT NOT NULL REFERENCES support_requests(id) ON DELETE CASCADE,
            author VARCHAR(8) NOT NULL CHECK (author IN ('user', 'admin', 'ai')),
            text TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_support_messages_request ON support_messages (request_id, id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_support_requests_user ON support_requests (user_id, id DESC)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS model_price_state (
            model_key VARCHAR(64) PRIMARY KEY,
            base_api_usd NUMERIC(14,6) NOT NULL,
            live_api_usd NUMERIC(14,6) NOT NULL,
            discount_pct INTEGER NOT NULL DEFAULT 0 CHECK (discount_pct BETWEEN 0 AND 99),
            promo_active BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS model_reasoning_caps (
            model_id VARCHAR(120) PRIMARY KEY,
            reasoning_supported BOOLEAN,
            reasoning_off_supported BOOLEAN,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON support_messages, model_price_state, model_reasoning_caps TO gptstudio_app;
                GRANT USAGE, SELECT ON SEQUENCE support_messages_id_seq TO gptstudio_app;
            END IF;
        END $$""")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
