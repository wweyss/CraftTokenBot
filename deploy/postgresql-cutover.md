# PostgreSQL cutover (closed beta)

This change replaces SQLite with a fresh PostgreSQL schema. It does not import or delete the existing SQLite file. The owner has confirmed that there are no production customers or purchased CT balances to migrate. Old beta data and counters will not be carried over. Keep the existing SQLite backup and take a fresh backup immediately before cutover.

## Before merging this PR

- Do not merge until the PostgreSQL CI integration suite passes and the team reviews the change.
- Inspect the running Compose project on the VPS (service names, shared network, PostgreSQL version, database list, disk space) without printing environment secrets.
- Keep production deployment gated while preparing the cutover. The existing root-owned deployment script is installed outside Git and does not apply Alembic migrations yet. Changing a script in Git alone does not update that installed copy.
- Prepare an isolated staging PostgreSQL database and dedicated credentials. Use a separate bot token for staging or run DB-only smoke tests; never start two polling bots with the production token.
- Create a clean dedicated production database and a non-superuser application role. Do not reuse the PostgreSQL container administrator. Use a separate migration role with DDL permissions where practical. Do not publish PostgreSQL to the Internet.
- Keep credentials in protected server configuration; never put actual DSNs or passwords in Git, command arguments, screenshots, or chat. URL-encode password components. Configure DATABASE_URL as postgresql+asyncpg:// with the verified internal Compose service hostname and the dedicated database.
- Recheck current SQLite and PostgreSQL backups, the application .env backup and the existing production image. Protect the pre-cutover image with a separate rollback tag before replacement.
- Keep OpenRouter's external key spending limit active. Starting with an empty database resets trial counters and consent.

## Schema and testing

The first migration creates users, wallets, ledger, dialogs, messages, preferences, ai_attempts, image_trial, and image_retry. It uses BIGINT for Telegram IDs and integer demo credits, TIMESTAMPTZ for stored event timestamps, foreign keys, nonnegative balance constraints, and identity columns. No real-money billing, payment or referral functionality is introduced.

The adapter uses async SQLAlchemy Core with asyncpg and connection pooling. Wallet changes and ledger entries are atomic; registration is idempotent under concurrency. A PostgreSQL transaction advisory lock serializes the shared AI quota and unique constraints protect the singleton image trial. Handler isolation is in-process only; keep one polling bot instance until cross-process state coordination is implemented.

CI starts a disposable PostgreSQL 16 instance and runs Alembic upgrade twice, then the model routing and integration tests. Tests reset only the explicitly named disposable database and role. Never point TEST_DATABASE_URL at an actual user database.

## Apply the initial migration

Use the reviewed new image in a one-off container with a verified PostgreSQL target and appropriate migration credentials:
```sh
python -m alembic upgrade head
```

The command creates tables in the configured PostgreSQL database; the existing SQLite file is untouched. The bot startup only verifies the expected schema revision, and will not automatically create, migrate or reset it. A production deployment must not replace the live bot until the target database is reachable, the reviewed migration succeeds, and a one-off application-role schema check passes:
```sh
python -c 'import asyncio; from database import Database; exec("async def check():\\n    d=Database()\\n    try:\\n        await d.init()\\n    finally:\\n        await d.close()"); asyncio.run(check())'
```

The exact Compose cutover commands must be checked against the actual VPS config before running. Update the installed deployment script (review, syntax check, and explicit migration/preflight step) before re-enabling automatic production deployments. Do not run Alembic against an unverified target. Test migrations in staging first.

## Verification and rollback

After the first production start, verify /start, /balance (100 test CT), model selection, fresh AI consent, history, and request quotas. Confirm PostgreSQL rows without exposing message content. Restart the bot and verify persistence. Keep Xray, Redis and the existing database container running.

If cutover fails, stop the new bot and restore the pre-cutover image and server configuration, then verify the old SQLite-based bot. Do not automatically downgrade PostgreSQL or delete its data. Preserve both database states. Do not merge additional application changes during cutover. This initial downgrade is deliberately disabled because it would destroy the new schema.

Before paid CT, add idempotent financial operations, reservations/settlements, immutable financial journal controls, versioned pricing, reconciliation, payment webhook handling, separate migration privileges, automatic backups and verified restores. This migration is the storage foundation, not a finished billing system.

## Automated deployment after cutover

The reviewed replacement for `/usr/local/sbin/gptstudio-deploy` is tracked in `deploy/gptstudio-deploy.sh`. Keep `DEPLOY_ENABLED` disabled during installation and cutover preparation. The root-owned migration file `/etc/gptstudio/migrator.env` must have mode 0600 and contain only the dedicated migrator DATABASE_URL. The application DATABASE_URL remains in app/.env. Neither URL is logged.

Each deployment builds the new image, checks the target identities, creates a protected PostgreSQL dump and checks its archive listing, runs Alembic with the migrator role, and checks the application schema and grants using the Compose environment before replacing the bot. It retains the previous image under gptstudio-bot:rollback. Automatic image rollback is refused when the Alembic revision changes; database rollback is never automatic. The dump listing is not a full restore test. Regular backup retention and off-host copies are separate tasks.

Every future migration must be tested on staging and reviewed for compatibility with the still-running application, including explicit least-privilege grants for new tables/sequences and an updated application schema revision. Destructive or incompatible changes need a separately approved maintenance window. Protect main and deployment workflow changes; repository write access and a root-owned deploy path are powerful. During initial SQLite cutover, preserve a separate pre-cutover image tag and fresh SQLite backup. Do not switch back to SQLite after accepting new real balances or production writes without a reconciliation plan.
