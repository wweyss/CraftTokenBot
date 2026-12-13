# Sprint 6 — progress checkpoint

## Done (branch feat/sprint6-web-platform)
- **Video tuning**: economy defaults per model (5 s, 480p; Veo 3.1 Lite 4 s/720p), `generate_audio=false` and `resolution` sent to
  OpenRouter, price taken from the SKU of the chosen resolution (not the 1080p maximum). Five models available:
  Wan (happywan), Grok Video 1.5 Lite, Seedance 2.5 (token formula, flagged estimated), Hailuo (hailuo-3-max; hailuo-01 is not in the live list), Veo 3.1 Lite.
- **Accounts**: migration `0008_web_platform` (telegram_id, auth_identities, web_sessions, auth_challenges, generation_jobs), SCHEMA_REVISION, grants.
- **Auth API**: `/api/auth/{methods,me,logout,email/send-code,email/verify-code,yandex/start,yandex/callback}`; hashed sessions, CSRF+Origin, OTP (HMAC, TTL, attempts, cooldown), PKCE+state.
- **History API**: `/api/miniapp/history`, `/{id}`, `/{id}/download` (owner only, private storage, traversal-safe).
- **Pages**: `/` landing, `/app` workspace (sidebar/drawer, auth modal, catalog, history), `/miniapp`; flag `WEB_PLATFORM_ENABLED` (default off).
- Tests: `tests/test_sprint6.py` (+ updated video tests).

## Not done (next steps)
- Durable job worker + browser execution of generate/edit/text via cookie session (reserve → provider → private save → capture; reconciliation). The `generation_jobs` table and history/download read side exist, nothing writes jobs yet.
- Result storage writer, retention cleanup, Range for video.
- Telegram login/link challenge via the bot (`Database.link_telegram` exists, no bot flow); safe account merge.
- Telegram handlers still use the Telegram id as account id (correct for all existing accounts; web-only accounts have no Telegram).
- Studio/chat/editor UI in the browser, guest pending-action resume, YooKassa, legal documents text, Playwright/visual checks, PostgreSQL tests for the new SQL (need TEST_DATABASE_URL).
