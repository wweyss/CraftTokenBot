"""Payment intents remember the legal edition accepted at checkout; the crypto gateway becomes an allowed provider.

Additive: two nullable columns and a wider provider CHECK; no rows are touched.
"""
from alembic import op

revision = "0035_payment_legal_cryptobot"
down_revision = "0034_support_crm_promo"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE payment_intents ADD COLUMN IF NOT EXISTS legal_hash TEXT")
    op.execute("ALTER TABLE payment_intents ADD COLUMN IF NOT EXISTS legal_effective TEXT")
    op.execute("ALTER TABLE payment_intents DROP CONSTRAINT IF EXISTS payment_intents_provider_check")
    op.execute("ALTER TABLE payment_intents ADD CONSTRAINT payment_intents_provider_check "
               "CHECK (provider IN ('telegram_stars','yookassa','cryptobot'))")


def downgrade():
    op.execute("ALTER TABLE payment_intents DROP CONSTRAINT IF EXISTS payment_intents_provider_check")
    op.execute("ALTER TABLE payment_intents ADD CONSTRAINT payment_intents_provider_check "
               "CHECK (provider IN ('telegram_stars','yookassa'))")
    op.execute("ALTER TABLE payment_intents DROP COLUMN IF EXISTS legal_effective")
    op.execute("ALTER TABLE payment_intents DROP COLUMN IF EXISTS legal_hash")
