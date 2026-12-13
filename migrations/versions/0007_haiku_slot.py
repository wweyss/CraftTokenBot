"""Balanced 16-model catalog: add the 'haiku' text slot to preferences.model_slot.

Slots removed from the catalog (gemini, qwen, ...) stay allowed here so no stored row violates the constraint;
the application safely maps any slot it no longer sells to 'primary' (DeepSeek V4).
"""
from alembic import op

revision = "0007_haiku_slot"
down_revision = "0006_sprint5_slots_claims"
branch_labels = None
depends_on = None

# Frozen list (migrations must not import application code).
SLOTS = ("primary", "gpt", "claude", "gemini", "r1", "gpt4o",
         "qwen", "sonar", "o3mini", "gemini_pro", "grok", "haiku")

STATEMENTS = (
    "ALTER TABLE preferences DROP CONSTRAINT IF EXISTS preferences_model_slot_check",
    "ALTER TABLE preferences ADD CONSTRAINT preferences_model_slot_check CHECK (model_slot IN ("
    + ",".join(f"'{slot}'" for slot in SLOTS) + "))",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
