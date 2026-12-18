"""Library retention 90 days: the history_retention CHECK accepts '90d', the default becomes '90d' and accounts that were on the old '30d' default move to it.

Data-preserving (no row is deleted; previously hidden works stay hidden). Take a database backup before applying (AGENTS.md)."""
from alembic import op

revision = "0043_retention_90d"
down_revision = "0042_codex_text_slot"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE users DROP CONSTRAINT IF EXISTS users_history_retention_check",
    "ALTER TABLE users ADD CONSTRAINT users_history_retention_check CHECK (history_retention IN ('1h','24h','7d','30d','90d'))",
    "ALTER TABLE users ALTER COLUMN history_retention SET DEFAULT '90d'",
    "UPDATE users SET history_retention='90d' WHERE history_retention='30d'",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
