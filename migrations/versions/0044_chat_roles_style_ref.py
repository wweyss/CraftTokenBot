"""«Референс стиля» опубликованного тренда (generation_jobs.style_ref_key/mime) и пользовательские «Роли» чата (chat_roles).

Только аддитивные изменения: ни одна строка не изменяется и не удаляется. Перед применением сделайте резервную копию базы (AGENTS.md)."""
from alembic import op

revision = "0044_chat_roles_style_ref"
down_revision = "0043_retention_90d"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS style_ref_key TEXT")
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS style_ref_mime VARCHAR(40)")
    op.execute("""CREATE TABLE IF NOT EXISTS chat_roles (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        name VARCHAR(40) NOT NULL,
        icon VARCHAR(8) NOT NULL DEFAULT '',
        description VARCHAR(120) NOT NULL DEFAULT '',
        prompt TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT chat_roles_len CHECK (char_length(prompt) <= 2000)
    )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_roles_user ON chat_roles (user_id, id)")


def downgrade():
    op.execute("DROP TABLE IF EXISTS chat_roles")
    op.execute("ALTER TABLE generation_jobs DROP COLUMN IF EXISTS style_ref_mime")
    op.execute("ALTER TABLE generation_jobs DROP COLUMN IF EXISTS style_ref_key")
