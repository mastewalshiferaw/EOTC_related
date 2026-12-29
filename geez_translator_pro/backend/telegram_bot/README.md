# Telegram Bot MVP (አስተርእየ ቃል)

This bot lets users send **Ge'ez text** or a **Ge'ez manuscript photo** in Telegram and receive:
1. Source text (typed directly, or OCR-extracted from a photo via the deterministic pipeline, no LLM in OCR)
2. Translation to Amharic / English / Ge'ez
3. A "Save to workspace" action that stores the result as a `GezDocument`

## What was built

- `telegram_bot/` Django app
- Webhook endpoint: `POST /api/telegram/webhook/`
- Long-polling command for local development: `python manage.py telegram_poll`
- Webhook setup command: `python manage.py set_telegram_webhook --url https://<host>/api/telegram/webhook/`
- Models:
  - `TelegramUser` (chat preferences + rate-limit window)
  - `BotRequest` (audit log: status, chars, provider, error; no image bytes)

## Step-by-step setup

### 1. Create a bot token
1. Open Telegram and chat with `@BotFather`.
2. Run `/newbot` and follow prompts.
3. Copy the bot token.

### 2. Configure environment (`backend/.env` or host env vars)
Add:

```env
TELEGRAM_BOT_TOKEN=<token-from-botfather>
TELEGRAM_WEBHOOK_SECRET=<long-random-secret>
# Optional: restrict who can use the bot (comma-separated Telegram chat IDs)
TELEGRAM_ALLOWED_CHAT_IDS=
# Rate limit (default 10 images/hour per chat)
TELEGRAM_RATE_LIMIT_PER_HOUR=10
TELEGRAM_RATE_LIMIT_WINDOW_SECONDS=3600
```

Notes:
- Keep `TELEGRAM_WEBHOOK_SECRET` private. Telegram will send it back in `X-Telegram-Bot-Api-Secret-Token`.
- If `TELEGRAM_ALLOWED_CHAT_IDS` is empty, any chat can use the bot.

### 3. Install deps and run migrations
From `backend/`:

```powershell
pip install -r requirements.txt
python manage.py migrate
```

### 4. Run locally (polling mode, no public URL needed)
From `backend/`:

```powershell
python manage.py telegram_poll
```

This deletes any existing webhook (Telegram cannot use webhook + polling at the same time) and starts long polling.

Send `/start` to your bot in Telegram, then send a cropped manuscript photo.

### 5. Run in production (webhook mode)
1. Deploy backend with HTTPS (e.g. Render). Ensure `ALLOWED_HOSTS` includes your host (already handled by `RENDER_EXTERNAL_HOSTNAME`).
2. Set env vars (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, etc.).
3. Register webhook:

```powershell
python manage.py set_telegram_webhook --url https://<your-host>/api/telegram/webhook/
```

4. Verify in Telegram with `/start` and a photo.

To remove webhook:

```powershell
python manage.py set_telegram_webhook --delete
```

## Bot commands / actions

- `/start` - intro + language picker (+ Mini App button when `TELEGRAM_MINI_APP_URL` is set)
- `/app` - open the Crop & Edit Mini App (`/tg`)
- `/lang` - choose target language (Amharic / English / Ge'ez)
- `/help` - usage and privacy notes
- Text message - translates typed Ge'ez text to your target language
- Photo message - OCR + translation reply
- Inline buttons after translation:
  - `To <lang>` - re-translate the same OCR text without re-OCR
  - `Save to workspace` - saves OCR + translation as `translator.GezDocument`

## Telegram Mini App (`/tg`)

The Next.js `/tg` route provides an in-Telegram **Crop → Review & Edit → Translate** workflow so users can crop manuscript photos, fix any OCR characters before calling the LLM, and then copy, save to workspace, or send the result back to chat.

To enable it:
1. Deploy the frontend with HTTPS and set `TELEGRAM_MINI_APP_URL=https://<your-frontend-host>/tg` in `backend/.env`.
2. Run `python manage.py set_telegram_webhook --url https://<your-backend-host>/api/telegram/webhook/` (or `python manage.py telegram_poll` for local dev) to register the chat menu button.
3. The Mini App authenticates **Send to Chat** and **Save** requests via `POST /api/telegram/mini-app/submit/` using Telegram WebApp `initData` HMAC-SHA256 verification.

## Guardrails (MVP)

- Rate limit per chat (default 10/hour).
- Max image size guard (10 MB).
- Empty/too-short OCR (< 5 chars) does not call the LLM.
- Webhook secret verification when `TELEGRAM_WEBHOOK_SECRET` is set.
- Optional chat allowlist via `TELEGRAM_ALLOWED_CHAT_IDS`.
- Images are not logged; image is only stored when user taps "Save to workspace".

## Known MVP limits / next steps

- No streaming to Telegram (batch translation is used in chat; the Mini App `/tg` streams tokens).
- "Save to workspace" currently creates `GezDocument` records. Next: link to the Verified Edition project/line model when that feature lands.
- Background thread processing is simple; for higher scale move to a real task queue.
- Group chats/albums are intentionally ignored in MVP.