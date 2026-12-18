"""Chat messages are linked to their generation job (the question is committed on receipt, the answer idempotently when the job settles)
and price-experiment exposures («the user saw this price») are counted per experiment / user / model.

Additive only: a new nullable column, new indexes and a new table; no existing data is touched.
"""
from alembic import op

revision = "0038_chat_job_link_price_exposure"
down_revision = "0037_support_group_routing"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS job_id UUID")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_job_role ON messages (job_id, role) WHERE job_id IS NOT NULL")
    op.execute("""
        CREATE TABLE IF NOT EXISTS price_exposures (
            exp_id TEXT NOT NULL,
            user_id BIGINT NOT NULL REFERENCES users(user_id),
            model_key VARCHAR(64) NOT NULL,
            arm VARCHAR(8) NOT NULL,
            views INTEGER NOT NULL DEFAULT 1,
            first_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (exp_id, user_id, model_key)
        )""")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE ON price_exposures TO gptstudio_app;
            END IF;
        END $$""")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
