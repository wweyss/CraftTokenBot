"""«Проекты»: таблица projects и необязательный project_id у dialogs и generation_jobs.

Только аддитивные изменения: существующие строки не меняются (project_id = NULL = «без проекта»). Внешний ключ — одноколоночный
ON DELETE SET NULL: удаление проекта обнуляет только project_id и никогда не трогает user_id (владельца задания может менять
слияние аккаунтов). Владелец проверяется сервером (projects.py). Перед применением сделайте резервную копию базы (AGENTS.md)."""
from alembic import op

revision = "0045_projects"
down_revision = "0044_chat_roles_style_ref"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE IF NOT EXISTS projects (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        title VARCHAR(60) NOT NULL,
        icon VARCHAR(8) NOT NULL DEFAULT '',
        description VARCHAR(300) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT projects_title_nonempty CHECK (char_length(btrim(title)) > 0)
    )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_projects_user ON projects (user_id, id)")
    op.execute("ALTER TABLE dialogs ADD COLUMN IF NOT EXISTS project_id BIGINT REFERENCES projects(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS project_id BIGINT REFERENCES projects(id) ON DELETE SET NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_dialogs_project ON dialogs (project_id) WHERE project_id IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_generation_jobs_project ON generation_jobs (project_id, created_at DESC) WHERE project_id IS NOT NULL")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_generation_jobs_project")
    op.execute("DROP INDEX IF EXISTS ix_dialogs_project")
    op.execute("ALTER TABLE generation_jobs DROP COLUMN IF EXISTS project_id")
    op.execute("ALTER TABLE dialogs DROP COLUMN IF EXISTS project_id")
    op.execute("DROP TABLE IF EXISTS projects")
