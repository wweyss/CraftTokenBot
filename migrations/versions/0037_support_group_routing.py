"""Persist Telegram support card routing and deduplicate operator replies."""
from alembic import op

revision = "0037_support_group_routing"
down_revision = "0036_support_screenshots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS support_group_cards (
            request_id BIGINT NOT NULL REFERENCES support_requests(id) ON DELETE CASCADE,
            user_message_id BIGINT NOT NULL REFERENCES support_messages(id) ON DELETE CASCADE,
            chat_id BIGINT NOT NULL,
            message_id BIGINT,
            claimed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            sent_at TIMESTAMPTZ,
            PRIMARY KEY (request_id, user_message_id, chat_id),
            UNIQUE (chat_id, message_id)
        )""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS support_group_replies (
            chat_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            request_id BIGINT NOT NULL REFERENCES support_requests(id) ON DELETE CASCADE,
            admin_id BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (chat_id, message_id)
        )""")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON support_group_cards, support_group_replies TO gptstudio_app;
            END IF;
        END $$""")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
