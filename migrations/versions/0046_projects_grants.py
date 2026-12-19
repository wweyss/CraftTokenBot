"""Права на projects и projects_id_seq (идемпотентно; ошибки роли/привилегий не прерывают миграцию)."""
from alembic import op

revision = "0046_projects_grants"
down_revision = "0045_projects"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("DO $$ BEGIN GRANT SELECT, INSERT, UPDATE, DELETE ON projects TO PUBLIC; EXCEPTION WHEN OTHERS THEN NULL; END $$;")
    op.execute("DO $$ BEGIN GRANT USAGE, SELECT, UPDATE ON SEQUENCE projects_id_seq TO PUBLIC; EXCEPTION WHEN OTHERS THEN NULL; END $$;")


def downgrade():
    pass
