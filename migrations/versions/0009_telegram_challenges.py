"""Sprint 6: bot-confirmed Telegram login/link challenges. Additive: widens the challenge kinds, adds two nullable columns."""
from alembic import op

revision = "0009_telegram_challenges"
down_revision = "0008_web_platform"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE auth_challenges DROP CONSTRAINT IF EXISTS auth_challenges_kind_check",
    "ALTER TABLE auth_challenges ADD CONSTRAINT auth_challenges_kind_check CHECK (kind IN ('email_otp','telegram_login','telegram_link'))",
    "ALTER TABLE auth_challenges ADD COLUMN user_id BIGINT REFERENCES users(user_id)",
    "ALTER TABLE auth_challenges ADD COLUMN telegram_id BIGINT",
    "CREATE INDEX auth_challenges_code ON auth_challenges(kind, code_hmac) WHERE consumed_at IS NULL",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
