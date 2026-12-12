"""Sprint 5: text slots for the expanded catalog, durable request-id claims, estimated-cost flag."""
from alembic import op

revision = "0006_sprint5_slots_claims"
down_revision = "0005_antifraud_referrals"
branch_labels = None
depends_on = None

# Frozen list (migrations must not import application code). 'gpt' is the legacy pre-Sprint-3 slot.
SLOTS = ("primary", "gpt", "claude", "gemini", "r1", "gpt4o",
         "qwen", "sonar", "o3mini", "gemini_pro", "grok")

STATEMENTS = (
    "ALTER TABLE preferences DROP CONSTRAINT IF EXISTS preferences_model_slot_check",
    "ALTER TABLE preferences ADD CONSTRAINT preferences_model_slot_check CHECK (model_slot IN ("
    + ",".join(f"'{slot}'" for slot in SLOTS) + "))",
    # api_usd of a settled operation is either the provider's reported cost or our estimate; keep them apart.
    "ALTER TABLE ledger ADD COLUMN api_usd_estimated BOOLEAN NOT NULL DEFAULT FALSE",
    # Durable replay guard for Mini App requests: survives Redis loss and bot restarts.
    """CREATE TABLE request_claims (
        user_id BIGINT NOT NULL REFERENCES users(user_id),
        request_id TEXT NOT NULL CHECK (char_length(request_id) BETWEEN 8 AND 40),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, request_id)
    )""",
    "CREATE INDEX request_claims_created ON request_claims(created_at)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
