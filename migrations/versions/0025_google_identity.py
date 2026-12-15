"""Allow the 'google' sign-in provider in auth_identities. Additive: only the CHECK list is widened, no rows are touched."""
from alembic import op

revision = "0025_google_identity"
down_revision = "0024_site_trends"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE auth_identities DROP CONSTRAINT IF EXISTS auth_identities_provider_check")
    op.execute("ALTER TABLE auth_identities ADD CONSTRAINT auth_identities_provider_check "
               "CHECK (provider IN ('telegram','email','yandex','google'))")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
