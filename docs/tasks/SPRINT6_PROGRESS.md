# Sprint 6 — progress checkpoint

## Done (branch feat/sprint6-web-platform)
- Video economy defaults, per-resolution pricing, five OpenRouter models.
- Accounts `0008_web_platform`; `0009_telegram_challenges` (telegram_login / telegram_link challenges, user_id, telegram_id). `ensure_user` now also sets telegram_id + identity for new Telegram users.
- Auth API (email OTP, Yandex PKCE, **Telegram via bot**: `/api/auth/telegram/{start,verify}`, `/api/auth/link/telegram/{start,verify}`; bot `/start web_<code>` confirms with the real sender id; BOT_USERNAME env).
- Link conflicts: if the Telegram already owns an account, the web account is merged into it ONLY when it is empty (zero balances, no active jobs, no request-id clash); otherwise a controlled 409 (manual procedure).
- **Browser generations**: `POST /api/miniapp/generate` accepts a cookie session + CSRF (never when Telegram credentials are present). Actions: image/video generate, photo_edit (1–2 photos), text_request. Durable `generation_jobs` (idempotent by request_id+fingerprint, atomic reserve+job, max 3 active/account, bounded queue, 3 workers). Reserve → provider → private save → result stored → atomic capture+succeeded; provider error → atomic refund+failed; settlement failure → reconciliation, re-settled on restart WITHOUT another provider call; running job without result after restart → reconciliation (no resend, no blind refund).
- Private storage (`web_storage.py`): atomic writes, traversal-safe keys, retention sweep every 6 h (GENERATION_RETENTION_DAYS); downloads support HTTP Range (video).
- `/app` Studio: chat, images, video, photo editor (drag-and-drop, 2 slots), live feed with polling (visible tab only), download, guest pending action resumed once after login if price unchanged; Telegram login/link UI.
- Draft legal pages `/legal/{offer,privacy,tariffs,requisites}` + footer links.
- Tests: `tests/test_sprint6.py`, `tests/test_sprint6_jobs.py` (in-memory DB, mocked providers). Full suite: all non-PostgreSQL tests pass; `test_postgresql` fails only without TEST_DATABASE_URL (not run here). JS: 11/11 for index.html and docs/index.html, cmp OK.

## Not done / not verified
- New SQL (create_job, finalize_*, telegram challenges, merge) is NOT tested against PostgreSQL or under the gptstudio_app role (needs TEST_DATABASE_URL); the in-memory fake mirrors the intended semantics only.
- Yandex OAuth redirect loses a guest's pending form (page reload); email/Telegram flows resume it.
- Browser prompt assistant, dialog list API, music, YooKassa, Playwright/visual checks, real SMTP/Yandex/Telegram verification.
- Apply migration 0009 with backup before enabling; no merge / deploy performed.
