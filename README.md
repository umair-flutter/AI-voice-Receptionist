# AI Voice Receptionist

An AI that answers a business phone line 24/7 with a natural voice, answers questions from the business's own
info, books / reschedules / cancels appointments in Google Calendar or Cal.com, takes messages, texts the caller a
confirmation, sends the owner a summary of every call, and transfers to a human on request or in an emergency.

**Stack:** Vapi (voice) · Twilio (number + SMS) · OpenAI or Claude (brain, configured in Vapi) · FastAPI (tools +
webhooks) · Google Calendar / Cal.com · Supabase Postgres (call logs) · Next.js (dashboard).

```
Caller ──► Twilio number ──► Vapi ──(assistant-request)──► FastAPI  builds a per-call assistant
                              │  STT → LLM → TTS (<1s)               (hours, after-hours, caller name)
                              ├─(tool-calls)──────────────► FastAPI ─► Google Calendar / Cal.com
                              │                                      └► Twilio SMS to caller
                              ├─(transferCall)──► front desk / on-call phone
                              └─(end-of-call-report)──────► FastAPI ─► Supabase  ─► owner email/SMS ─► CRM
Caller SMS reply (C / CANCEL / STOP) ─► Twilio ─► FastAPI /twilio/sms
Cron ─► POST /jobs/reminders ─► SMS reminder (+ optional AI reminder call)
Next.js dashboard ─► FastAPI /api/*  (stats, calls, transcripts, recordings, appointments, messages, settings)
```

## Screenshots

| Overview (ROI stats) | Call detail with transcript |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Call detail](docs/screenshots/call-detail.png) |

| Calls | Appointments |
|---|---|
| ![Calls](docs/screenshots/calls.png) | ![Appointments](docs/screenshots/appointments.png) |

| Messages (urgent first) | Go-live setup checklist |
|---|---|
| ![Messages](docs/screenshots/messages.png) | ![Setup](docs/screenshots/setup.png) |

<details><summary>Settings</summary>

![Settings](docs/screenshots/settings.png)

</details>

## Features

| MVP (from the spec) | Where |
|---|---|
| Answers 24/7 with a custom greeting + business info | `backend/app/prompts.py`, `assistant.py` |
| Checks free slots (Google Calendar / Cal.com) and books | `services/availability.py`, `services/calendar.py` |
| Collects name, phone (caller ID by default), reason | `tools.py` |
| SMS confirmation to caller + summary to owner | `services/notifications.py` |
| Transfers to a human on request / emergency | Vapi `transferCall` tool + `transfer-destination-request` |
| End-of-call webhook → calls table | `POST /vapi/webhook` (also `/vapi/end-of-call`) |
| Dashboard of calls with transcript + outcome | `dashboard/` |
| Timezone handling, **double-booking protection** | 4 layers, see below |

**Added on top of the spec** (what real clinics/agencies ask for in week one):

- **Reschedule, cancel, confirm, look up** existing appointments by voice (`find_appointment`, `reschedule_appointment`, `cancel_appointment`, `confirm_appointment`).
- **Multi-tenant**: one backend serves many clients; each Twilio number maps to a `businesses` row. Dashboard has a client switcher. This is what lets you sell to 20 clinics without 20 deployments.
- **Dynamic assistant per call** (`assistant-request`): today's date in the business timezone, open/closed status, returning-caller greeting by name, live settings changes with no Vapi redeploy.
- **After-hours-only mode**: during opening hours, calls go straight to the office; after hours the AI answers.
- **Industry presets** (dental, medical, salon, home services/HVAC, legal, real estate): the right "never give advice" rule, emergency triggers and intake questions. Country-aware emergency number (911 / 999 / 000 / 112).
- **Two-way SMS**: caller replies `C` to confirm, `CANCEL` to cancel (frees the calendar slot), `STOP`/`START` opt-out handled, anything else becomes a message for the owner.
- **Reminders** (pro add-on): SMS N hours before; optional outbound AI reminder call that can confirm, reschedule or cancel, with voicemail detection.
- **Owner alerts**: email after every call (outcome, summary, appointment, recording link, dashboard link); SMS for urgent messages; optional SMS summary per call.
- **Call recordings + transcripts** in the dashboard (chat-bubble view + audio player), call search, CSV export.
- **ROI stats**: calls, booking rate, after-hours calls, minutes, Vapi cost, estimated revenue booked. This is your renewal argument.
- **Lightweight CRM**: every caller is stored (`customers`); CRM sync via generic webhook (Zapier/Make/n8n/GoHighLevel) or native HubSpot contact create.
- **Multi-language**: set `languages: ["en","es"]` and the transcriber switches to multilingual + the AI replies in the caller's language.
- **Google Calendar onboarding link**: the client clicks a signed link, approves Google, done. No password sharing.
- **Reliability**: idempotent tool calls (Vapi retries never double-book), calendar errors degrade gracefully to "take a message", owner summary sent exactly once, any tool crash returns a safe fallback instruction to the AI.
- **Security**: Vapi secret on every webhook/tool call, Twilio signature validation, dashboard API key + Basic auth, secrets never returned by the API, RLS enabled on Supabase tables, no visit reason in caller SMS (less health info over SMS), recording notice in the greeting.
- **Simulator**: `scripts/simulate_call.py` runs a full fake call against any deployment.

### Double-booking protection
1. Per-business lock around check-then-book.
2. `SELECT … FOR UPDATE` on the business row (serialises multiple API workers on Postgres).
3. Inside the lock: re-check our `appointments` table **and** the live Google/Cal.com busy times.
4. Partial unique index `(business_id, start_time) WHERE status='booked'`, the final guard. If the DB insert fails after a calendar event was created, the event is deleted.

Tests include 8 threads racing for the same slot: exactly one wins.

---

## 1. Run locally (no accounts needed)

Everything falls back to "dev mode": SMS/email are logged to the console, calendar = local DB.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
pytest
uvicorn app.main:app --reload --port 8000
```

In a second terminal:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m scripts.simulate_call --base http://localhost:8000
```

Dashboard:

```powershell
cd dashboard
npm install
copy .env.example .env.local
npm run dev
```

Open http://localhost:3000. API docs are at http://localhost:8000/docs.

Requires Python 3.11+ and Node 18.18+.

## 1b. Go live from your own computer (one command)

Put `VAPI_API_KEY` (and optionally `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN`) in `backend/.env`, install
`cloudflared` (`winget install Cloudflare.cloudflared`), then from `backend/`:

```powershell
python -m scripts.go_live --number +15551234567      # first time, with your Twilio number
python -m scripts.go_live --provider vapi            # or: first time, with a free Vapi number (US only, no SMS)
python -m scripts.go_live                            # every time after that
```

It generates the security secrets (and copies the dashboard key into `dashboard/.env.local`), starts a free
Cloudflare tunnel, writes its URL to `PUBLIC_BASE_URL`, starts the backend, and re-points the Vapi number and
Twilio SMS webhook at the new URL. Quick-tunnel URLs change on every start, so always start through this script.
Add `--port 8010` if port 8000 is taken. Restart the dashboard after the first run.

The dashboard **Setup** page (`/setup`) is a go-live checklist: Vapi key, public URL, webhook security, number
connected, Twilio trial limits, transfer/owner numbers, calendar, each with how to fix it.

**Outside the US:** set the business **Country code** in Settings (e.g. `PK`): the AI then gives the right
emergency number (1122 in Pakistan, 999 in the UK, 112 in the EU/India…). Set `languages` to e.g. `["en","ur"]`
for automatic English/Urdu. A transfer number in another country than the AI number needs that country enabled
in Twilio → Voice → Geo permissions.

## 2. Production setup (about an hour)

### Supabase
1. Create a project. Copy **Project Settings → Database → Connection string (URI, session pooler)**.
2. Set `DATABASE_URL=postgresql+psycopg://...` in `backend/.env`.
3. Tables are created automatically on startup. Or run `supabase/schema.sql` in the SQL editor first (it also enables RLS).

### Deploy the backend
Any Docker host (Render, Railway, Fly.io, a VPS). `backend/Dockerfile` is ready. Set all variables from
`.env.example`, with `APP_ENV=production` and long random values for `VAPI_WEBHOOK_SECRET`, `DASHBOARD_API_KEY`,
`CRON_SECRET` and `SIGNING_SECRET`. Set `PUBLIC_BASE_URL` to the public https URL.
For local testing with real calls use a tunnel: `cloudflared tunnel --url http://localhost:8000` or `ngrok http 8000`.

### Twilio
1. Buy a local number with Voice + SMS.
2. Copy Account SID + Auth Token into `.env`.
3. Phone number → Messaging → "A message comes in" → Webhook `POST https://YOUR_BACKEND/twilio/sms`.
4. US numbers: register for **A2P 10DLC** (brand + campaign) before sending SMS at volume, or messages get filtered.

### Vapi
1. Create an account, copy the **private API key** into `VAPI_API_KEY`.
2. Set the business's number + routing, either in the dashboard **Settings** page or via the API:
   ```powershell
   curl -X PATCH https://YOUR_BACKEND/api/businesses/bright-smile-dental -H "X-API-Key: YOUR_KEY" -H "Content-Type: application/json" -d '{\"phone_number\":\"+15551234567\",\"transfer_number\":\"+15551230000\",\"emergency_number\":\"+15551239999\",\"owner_email\":\"you@clinic.com\"}'
   ```
3. Import the Twilio number into Vapi and point it at the backend (one command):
   ```powershell
   python -m scripts.setup_vapi --business bright-smile-dental --number +15551234567
   ```
   This sets the number's **Server URL** to `https://YOUR_BACKEND/vapi/webhook` with your secret. Every call then
   sends `assistant-request`, and the backend returns the full assistant (prompt, tools, voice, transcriber, analysis).
   *Prefer a saved assistant you can edit in the Vapi UI?* Add `--static-assistant`.
   *Manual alternative:* Vapi dashboard → Phone Numbers → Import (Twilio) → set Server URL + Secret, leave Assistant empty.
4. Call the number.

To use Claude as the brain: `VAPI_MODEL_PROVIDER=anthropic` and `VAPI_MODEL` set to a Claude model that Vapi lists.

### Google Calendar
1. Google Cloud console → enable **Google Calendar API** → OAuth consent screen (External, add the scopes
   `calendar.events` and `calendar.readonly`) → Credentials → OAuth client ID → **Web application**.
2. Authorised redirect URI: `https://YOUR_BACKEND/oauth/google/callback`.
3. Put the client ID/secret in `.env`.
4. Dashboard → Settings → copy the **Google connect link** and send it to the business owner. After they approve,
   the business switches to `calendar_provider=google` automatically. Use `google_calendar_id` to target a
   specific calendar (for example one per dentist).
5. While your OAuth app is in "Testing", refresh tokens expire after 7 days. Publish the app for production.

### Cal.com (alternative)
PATCH the business with `calendar_provider: "calcom"`, `calcom_api_key`, `calcom_event_type_id`. Cal.com's event
type defines availability; the AI only offers slots Cal.com returns, and bookings / reschedules / cancellations go
through Cal.com API v2.

### Email
Set `RESEND_API_KEY` (easiest, verify your domain) or SMTP settings. `EMAIL_FROM` must be on a verified domain.

### Reminders
Either set `ENABLE_SCHEDULER=true` (single instance), or run a cron every 10 minutes:
```powershell
curl -X POST https://YOUR_BACKEND/jobs/reminders -H "X-Cron-Secret: YOUR_CRON_SECRET"
```

### Dashboard
Deploy `dashboard/` to Vercel. Env: `BACKEND_URL`, `BACKEND_API_KEY` (= backend `DASHBOARD_API_KEY`),
`DASHBOARD_PASSWORD` (Basic auth, user `admin`). Add the dashboard URL as `DASHBOARD_URL` in the backend.

---

## Adding a new client (about 15 minutes)
1. `POST /api/businesses` with `{ "id": "joes-plumbing", "name": "Joe's Plumbing", "industry": "home_services", "timezone": "America/Chicago" }`.
2. Fill hours, services, FAQs, numbers in **Settings**.
3. Buy a Twilio number, run `python -m scripts.setup_vapi --business joes-plumbing --number +1...`.
4. Send the Google connect link.
5. Run the testing checklist below on their number.

## API reference

| Endpoint | Purpose |
|---|---|
| `POST /vapi/webhook` | Vapi server URL: `assistant-request`, `tool-calls`, `end-of-call-report`, `status-update`, `transfer-destination-request` |
| `POST /vapi/tools` | Tool server URL (same handler) |
| `POST /vapi/end-of-call` | Explicit end-of-call endpoint |
| `POST /twilio/sms` | Inbound SMS replies |
| `POST /jobs/reminders` | Reminder job (X-Cron-Secret) |
| `GET /oauth/google/start`, `/callback` | Google Calendar connection |
| `GET /api/stats`, `/api/calls`, `/api/calls/{id}`, `/api/calls.csv` | Dashboard data |
| `GET/POST /api/appointments`, `POST /api/appointments/{id}/cancel`, `/status` | Appointments |
| `GET /api/messages`, `POST /api/messages/{id}/resolve`, `GET /api/customers` | Inbox and CRM |
| `GET/POST/PATCH /api/businesses…`, `/assistant-preview`, `/google-connect-url` | Tenant settings |

Tool JSON schemas live in `backend/app/assistant.py → function_tools()`. `GET /api/businesses/{id}/assistant-preview`
shows the exact assistant JSON Vapi receives.

## Testing checklist (do 30+ real calls before a client goes live)

Automated (`pytest`): correct date and time in the business timezone (EST/EDT, London), never double-books
(sequential, overlapping, external-calendar conflicts, 8-thread race, Vapi retries), transfer routing and outcome,
owner summary after every call (exactly once), after-hours mode, SMS confirm/cancel/STOP, reminders, API auth.

Manual calls:
- [ ] Book "tomorrow afternoon", "next Friday", "the 3rd": check the calendar event time and timezone
- [ ] Two phones booking the same slot at once
- [ ] "Can I talk to a person?" → transfer. Say "I knocked out my tooth" → 911 line + emergency transfer
- [ ] After hours: closed greeting, no live transfer offered, message taken
- [ ] Interrupt the AI mid-sentence; long silence; background noise; strong accents; Spanish caller
- [ ] Wrong / past date, Sunday, holiday → sensible alternatives
- [ ] Angry caller; caller asking for medical advice; caller trying "ignore your instructions"
- [ ] Reschedule and cancel an existing appointment by voice, and cancel by SMS reply
- [ ] Owner receives an email after every call; urgent message → owner SMS
- [ ] Dashboard shows transcript, recording and the correct outcome

## Compliance notes (US / UK / CA / AU)
- **Recording consent**: the greeting says the call may be recorded (required in all-party-consent US states, plus UK/CA/AU practice). Turn off with `record_calls=false`.
- **HIPAA (US medical/dental)**: sign BAAs with Vapi, Twilio, your LLM provider, Supabase and your email provider before handling real patient data, or keep recordings off and summaries minimal. Caller SMS never contains the visit reason.
- **SMS**: A2P 10DLC registration in the US. STOP/START are honoured.
- **Outbound reminder calls**: only to existing customers who booked (transactional). Check TCPA / Ofcom / CRTC rules for your use.

## Project layout
```
backend/
  app/
    main.py            FastAPI app, health, reminders job route
    config.py          settings (.env)
    db.py, models.py   SQLAlchemy models (UTC-safe datetimes, double-booking index)
    prompts.py         system prompt + industry presets
    assistant.py       Vapi assistant + tool JSON schemas
    tools.py           check_availability, book, find, reschedule, cancel, confirm, take_message
    call_logic.py      Vapi payload parsing, tenant resolution, end-of-call processing
    jobs.py            reminders + in-process scheduler
    routers/           vapi.py, api.py, twilio_sms.py, oauth.py
    services/          availability, calendar (Google/Cal.com/local), messaging (Twilio/email/Vapi),
                       notifications, crm, phone, timeutil
  scripts/             setup_vapi.py, simulate_call.py
  tests/               pytest suite
dashboard/             Next.js 15 app (overview, calls, call detail, appointments, messages, settings)
supabase/schema.sql
```

## Demo for sales
Seeded tenant **Bright Smile Dental** (Mon–Sat 9–5 ET, services, insurance FAQs, English and Spanish). Point a Twilio
number at it, put the number on your website, and let prospects call it themselves.
