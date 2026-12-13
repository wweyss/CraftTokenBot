"""Add the 'astra' text slot (GPT Astra 6.3) to preferences.model_slot; every earlier slot stays valid."""
from alembic import op

revision = "0010_astra_slot"
down_revision = "0009_telegram_challenges"
branch_labels = None
depends_on = None

# Frozen list (migrations must not import application code).
SLOTS = ("primary", "gpt", "claude", "gemini", "r1", "gpt4o",
         "qwen", "sonar", "o3mini", "gemini_pro", "grok", "haiku", "astra")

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
