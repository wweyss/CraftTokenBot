"""Grant the app role only what the soft-hide TTL sweep needs (read/insert/update; no destructive rights)."""
from alembic import op

revision = "0013_grant_hidden_at_privileges"
down_revision = "0012_history_retention"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
                GRANT SELECT, INSERT, UPDATE ON dialogs TO gptstudio_app;
                GRANT UPDATE (hidden_at) ON generation_jobs TO gptstudio_app;
            END IF;
        END
        $$;
    """)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
