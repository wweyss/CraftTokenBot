"""Grok text slots (grok43, grok47) in preferences.model_slot (every earlier slot stays valid).

Additive only: a wider CHECK; no row is touched. Take a database backup before applying (AGENTS.md)."""
from alembic import op

revision = "0041_grok_text_slots"
down_revision = "0040_marketing_p0"
branch_labels = None
depends_on = None

# Frozen list (migrations must not import application code): the slots of 0030_opus_slot_notifications + the two Grok slots.
SLOTS = ("primary", "gpt", "claude", "gemini", "r1", "gpt4o",
         "qwen", "sonar", "o3mini", "gemini_pro", "grok", "haiku", "astra", "qwen3", "qwen_max",
         "deepseek_flash", "sonnet55", "fable52", "sol62", "gemini4", "qwen4_max", "qwen4_fast",
         "sonar_web", "sonar_pro_web", "opus55", "grok43", "grok47")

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
