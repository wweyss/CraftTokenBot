"""Additive PostgreSQL DDL to be wrapped in an Alembic revision after coordination.
Never imported by application startup; never execute directly in production.
The module has no revision number to avoid racing another team's migrations.
"""
STATEMENTS = (
    """CREATE TABLE marketing_campaigns (
        id UUID PRIMARY KEY,
        name VARCHAR(200) NOT NULL CHECK (char_length(btrim(name)) > 0),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE marketing_placements (
        id UUID PRIMARY KEY,
        campaign_id UUID NOT NULL REFERENCES marketing_campaigns(id),
        platform_name VARCHAR(200) NOT NULL,
        platform_url VARCHAR(1500),
        utm_source VARCHAR(100) NOT NULL,
        utm_medium VARCHAR(100) NOT NULL,
        utm_content VARCHAR(200),
        utm_term VARCHAR(200),
        spend_kopecks BIGINT CHECK (spend_kopecks >= 0),
        published_at TIMESTAMPTZ,
        planned_views BIGINT CHECK (planned_views >= 0),
        actual_views BIGINT CHECK (actual_views >= 0),
        creative_name VARCHAR(200),
        ad_url VARCHAR(1500),
        comment VARCHAR(2000),
        version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX marketing_placements_campaign ON marketing_placements(campaign_id, published_at)",
    """CREATE TABLE marketing_changes (
        id UUID PRIMARY KEY,
        admin_id BIGINT NOT NULL CHECK (admin_id > 0),
        action TEXT NOT NULL CHECK (action IN ('campaign_created','placement_created','placement_updated')),
        target_id UUID NOT NULL,
        before_data JSONB,
        after_data JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE marketing_clicks (
        id UUID PRIMARY KEY,
        placement_id UUID NOT NULL REFERENCES marketing_placements(id),
        platform TEXT NOT NULL CHECK (platform IN ('web','bot','miniapp')),
        browser_id UUID,
        suspected_automation BOOLEAN NOT NULL DEFAULT FALSE,
        occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX marketing_clicks_placement ON marketing_clicks(placement_id, occurred_at)",
    "CREATE INDEX marketing_clicks_expiry ON marketing_clicks(occurred_at) WHERE browser_id IS NOT NULL",
    """CREATE TABLE marketing_account_touches (
        click_id UUID PRIMARY KEY REFERENCES marketing_clicks(id),
        user_id BIGINT NOT NULL REFERENCES users(user_id),
        claimed_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX marketing_account_touches_user ON marketing_account_touches(user_id)",
    """CREATE TABLE marketing_events (
        id UUID PRIMARY KEY,
        event_type TEXT NOT NULL CHECK (event_type IN (
            'landing_visit','bot_start','miniapp_start','registration_started','registration_completed',
            'generation_completed','generation_failed','topup_started','topup_completed','payment_refunded')),
        operation_key VARCHAR(200) NOT NULL,
        user_id BIGINT REFERENCES users(user_id),
        browser_id UUID,
        platform TEXT NOT NULL CHECK (platform IN ('web','bot','miniapp')),
        placement_id UUID REFERENCES marketing_placements(id),
        occurred_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (event_type, operation_key)
    )""",
    "CREATE INDEX marketing_events_user ON marketing_events(user_id, occurred_at)",
    "CREATE INDEX marketing_events_placement ON marketing_events(placement_id, occurred_at)",
    "CREATE INDEX marketing_events_expiry ON marketing_events(occurred_at) WHERE browser_id IS NOT NULL",
)

# The shared runtime role can read/insert, update only editable placement fields
# and anonymize old visitor IDs; economic and identity tables are untouched.
GRANTS = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gptstudio_app') THEN
        REVOKE ALL ON marketing_campaigns, marketing_placements, marketing_changes,
            marketing_clicks, marketing_events, marketing_account_touches FROM gptstudio_app;
        GRANT SELECT, INSERT ON marketing_campaigns, marketing_changes TO gptstudio_app;
        GRANT SELECT, INSERT, UPDATE ON marketing_placements TO gptstudio_app;
        GRANT SELECT, INSERT ON marketing_clicks, marketing_events, marketing_account_touches TO gptstudio_app;
        GRANT UPDATE (browser_id) ON marketing_clicks, marketing_events TO gptstudio_app;
    END IF;
END $$;
"""
