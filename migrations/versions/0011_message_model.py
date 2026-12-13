"""Remember which text model produced each web-chat turn (nullable; older rows stay valid)."""
from alembic import op

revision = "0011_message_model"
down_revision = "0010_astra_slot"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS model_slot TEXT")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
