"""One trends catalog: every card has two switches (in_trends / in_hero) instead of a hero-or-trend placement.

Additive and data-preserving (no row is deleted, no column dropped):
* in_trends / in_hero — «В витрине Тренды» / «В ротации на главной (Hero)». Existing rows keep their old behaviour
  (a former 'hero' card stays hero-only, a former 'trend' card stays trends-only); new cards default to both.
* ref_id (unique), source_hash, media_sha, manual_edit — stable import identity, idempotent re-import and «do not overwrite a manual edit».
* demo_prompt — the original demonstration prompt, kept apart from the adapted user prompt (`prompt`).
* reference_count, disabled_reason — photos the template needs and why an imported card was left switched off.
* prompt widened to TEXT (the application limit is 4000 characters).
"""
from alembic import op

revision = "0026_unified_trends_catalog"
down_revision = "0025_google_identity"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS in_trends BOOLEAN NOT NULL DEFAULT TRUE")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS in_hero BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS ref_id VARCHAR(40)")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS source_hash VARCHAR(64)")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS media_sha VARCHAR(64)")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS manual_edit BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS demo_prompt TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS reference_count SMALLINT NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE site_trends ADD COLUMN IF NOT EXISTS disabled_reason VARCHAR(200) NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE site_trends ALTER COLUMN prompt TYPE TEXT")
    # old placement -> the two switches (runs once: afterwards the flags are the source of truth)
    op.execute("UPDATE site_trends SET in_trends = (placement = 'trend'), in_hero = (placement = 'hero') WHERE ref_id IS NULL AND NOT manual_edit")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_site_trends_ref ON site_trends (ref_id) WHERE ref_id IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_site_trends_created_by ON site_trends (created_by)")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
