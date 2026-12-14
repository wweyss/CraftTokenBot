"""Add the 2026-12 text slots (DeepSeek V4.1 Flash, Claude Sonnet 5.5 / Fable 5.2, GPT Sol 6.2, Gemini 4 Neon, Qwen4) to preferences.model_slot; every earlier slot stays valid."""
from alembic import op

revision = "0021_more_text_slots"
down_revision = "0020_miniapp_intake"
branch_labels = None
depends_on = None

# Frozen list (migrations must not import application code).
SLOTS = ("primary", "gpt", "claude", "gemini", "r1", "gpt4o",
         "qwen", "sonar", "o3mini", "gemini_pro", "grok", "haiku", "astra", "qwen3", "qwen_max",
         "deepseek_flash", "sonnet55", "fable52", "sol62", "gemini4", "qwen4_max", "qwen4_fast")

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
