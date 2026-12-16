"""Claude Opus text slot (opus55) in preferences.model_slot (every earlier slot stays valid) + the notification bell tables.

Additive only: a wider CHECK and two new tables; no existing data is touched."""
from alembic import op

revision = "0030_opus_slot_notifications"
down_revision = "0029_themes_trial_link_bonus"
branch_labels = None
depends_on = None

# Frozen list (migrations must not import application code).
SLOTS = ("primary", "gpt", "claude", "gemini", "r1", "gpt4o",
         "qwen", "sonar", "o3mini", "gemini_pro", "grok", "haiku", "astra", "qwen3", "qwen_max",
         "deepseek_flash", "sonnet55", "fable52", "sol62", "gemini4", "qwen4_max", "qwen4_fast",
         "sonar_web", "sonar_pro_web", "opus55")

STATEMENTS = (
    "ALTER TABLE preferences DROP CONSTRAINT IF EXISTS preferences_model_slot_check",
    "ALTER TABLE preferences ADD CONSTRAINT preferences_model_slot_check CHECK (model_slot IN ("
    + ",".join(f"'{slot}'" for slot in SLOTS) + "))",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)
    op.execute("""
        CREATE TABLE IF NOT EXISTS user_notifications (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            kind VARCHAR(20) NOT NULL,
            title VARCHAR(120) NOT NULL,
            body VARCHAR(300) NOT NULL DEFAULT '',
            link VARCHAR(200) NOT NULL DEFAULT '',
            ref VARCHAR(80),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            read_at TIMESTAMPTZ
        )""")
    # `ref` (a job id / moderation decision) makes a notification idempotent: one row per (account, kind, ref)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_user_notifications_ref ON user_notifications (user_id, kind, ref) WHERE ref IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_notifications_user ON user_notifications (user_id, id DESC)")
    # promotions / announcements reach only accounts that agreed to them in the profile (off by default)
    op.execute("""
        CREATE TABLE IF NOT EXISTS notification_settings (
            user_id BIGINT PRIMARY KEY,
            promos BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE ON user_notifications, notification_settings TO gptstudio_app;
                GRANT USAGE, SELECT ON SEQUENCE user_notifications_id_seq TO gptstudio_app;
            END IF;
        END
        $$;
    """)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
