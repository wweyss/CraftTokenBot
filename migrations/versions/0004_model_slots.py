"""Sprint 3 text catalog: widen preferences.model_slot to the new model slots."""
from alembic import op

revision = "0004_model_slots"
down_revision = "0003_stars_payments"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE preferences DROP CONSTRAINT IF EXISTS preferences_model_slot_check",
    "ALTER TABLE preferences ADD CONSTRAINT preferences_model_slot_check "
    "CHECK (model_slot IN ('primary','gpt','claude','gemini','r1','gpt4o'))",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
