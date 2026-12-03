# DocAppointment – Backend API

Flask REST API for a clinic appointment system with three roles: **patients** book and cancel their own visits, the **clinic manager** runs doctors, schedules and every booking, and **doctors** see their own schedule (read-only). Patients get WhatsApp confirmations and cancellations, and every role can reset a forgotten password with a code sent on WhatsApp.

Frontend: [Doctor_Appoinment_Booking_System_frontend](https://github.com/noorat420/Doctor_Appoinment_Booking_System_frontend)

## Features

### Roles and access
| Role | How the account is created | What it can do |
|---|---|---|
| Patient | Self sign-up (name, email, mobile, password) | Browse active doctors, see open times, book, view and cancel own appointments, update mobile number |
| Manager | Operator CLI only (`flask create-manager`) | Add/edit/deactivate doctors, create and block slots, book for patients, cancel any appointment, see who needs a phone call |
| Doctor | Created by a manager | Read-only schedule: today, and any day up to 30 days ahead |

Every route checks the caller's role. Logins are portal-aware: a patient can't sign in through the doctor or manager screens and vice versa.

### Doctors
- Designation and specialization from a fixed catalog
- Optional **qualifications** (e.g. `MBBS, MD (Cardiology)`) and an **about** text, shown to patients
- Optional WhatsApp number (for password reset)
- Deactivate instead of delete: hidden from patients, can't sign in, history is kept

### Slots and booking
- Bulk slot creation (date range, weekdays, working hours, slot length, optional break)
- Block/reopen single slots or a whole day; delete unbooked slots
- Booking is concurrency-safe: one active booking per slot, and a patient can't hold two appointments at the same time
- Appointment lifecycle: `scheduled` → `completed` (automatic once the slot ends) or `cancelled` (by patient or manager)
- All dates and times are clinic-local (`CLINIC_TIMEZONE`, default `Asia/Kolkata`); the server decides "today"

### WhatsApp (Twilio)
- Patients receive a confirmation when booked and a message when cancelled
- Delivery is tracked through a signed Twilio webhook. Patients without a number, not on WhatsApp, or whose message failed are flagged in the manager portal to be called
- Notifications never block a booking: if WhatsApp fails, the booking still succeeds

### Forgot password (all roles)
- 6-digit code sent to the account's WhatsApp number, valid 10 minutes, single use
- Only a keyed hash of the code is stored; 5 wrong attempts cancel it; 60 s resend cooldown
- Always answers with the same generic message, so it can't reveal which emails have accounts

### Security and robustness
- JWT auth (8 h tokens), salted password hashing (Werkzeug)
- Rate limits on login (failed attempts), sign-up, booking and password reset
- Consistent validation errors: `{"error": "...", "fields": {"field": "message"}}`
- Refuses to start in production with missing or default secrets
- Proxy-aware client IPs (Render), CORS restricted to configured origins

## Tech stack
- **Python 3.13**, Flask 3, Flask-SQLAlchemy, Flask-Migrate (Alembic)
- **PostgreSQL** on Neon in production, SQLite locally
- Flask-JWT-Extended, Flask-Limiter, Flask-CORS
- Twilio WhatsApp via its REST API (`requests`, no SDK)
- Gunicorn on Render
- pytest test suite

## Getting started

```bash
git clone https://github.com/noorat420/Doctor_Appoinment_Booking_System_backend.git
cd Doctor_Appoinment_Booking_System_backend

python -m venv venv
.\venv\Scripts\activate        # Windows
source venv/bin/activate       # macOS / Linux

pip install -r requirements.txt
```

Create a `.env` file (all optional locally; see [Environment variables](#environment-variables)):

```env
SECRET_KEY=change-me
JWT_SECRET_KEY=change-me-too
# Omit to use a local SQLite file (local.db)
DATABASE_URL=postgresql://user:password@ep-xxx-pooler.region.aws.neon.tech/neondb?sslmode=require
# Omit to disable WhatsApp (messages are skipped and flagged for a call)
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_WHATSAPP_FROM=+14155238886
```

Create the tables, add a manager, and run:

```bash
flask --app app db upgrade
flask --app app create-manager --name "Front Desk" --email desk@clinic.example --phone +919876543210
python app.py                  # http://127.0.0.1:5000
```

Then sign in to the frontend's manager portal (`/manager/login`), add doctors and create their slots.

## Operator commands

Run from the backend folder:

| Command | Purpose |
|---|---|
| `flask --app app create-manager --name … --email … [--phone …]` | Create a manager (prompts for the password) |
| `flask --app app set-phone --email … --phone …` | Set any account's WhatsApp number (e.g. a manager's, for password reset) |
| `flask --app app whatsapp-test --phone …` | Send one test WhatsApp message and print Twilio's answer with a hint |
| `flask --app app complete-appointments` | Persist `completed` on ended appointments (optional cron; the API already reports them as completed) |
| `flask --app app db upgrade` | Apply database migrations |

## API

All endpoints take and return JSON. Authenticated endpoints need `Authorization: Bearer <token>`.

### Public
| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Health check |
| POST | `/auth/register` | Patient sign-up (`name`, `email`, `phone`, `password`) |
| POST | `/auth/login` | Sign in (`email`, `password`, `portal`) → `access_token`, `role`, `name` |
| POST | `/auth/password/forgot` | Send a reset code on WhatsApp (`email`, `portal`) |
| POST | `/auth/password/reset` | Set a new password (`email`, `portal`, `code`, `password`) |
| POST | `/webhooks/twilio/status` | Twilio delivery reports (signature-checked) |

### Any signed-in user
| Method | Endpoint | Description |
|---|---|---|
| GET | `/auth/me` | Current user (`id`, `name`, `email`, `role`, `phone`) |

### Patient
| Method | Endpoint | Description |
|---|---|---|
| PUT | `/patient/profile/phone` | Set or change mobile (WhatsApp) number |
| GET | `/patient/doctors` | Active doctors; `page`, `limit`, `q` (search), `specialization` |
| GET | `/patient/doctors/:id` | Doctor details incl. qualifications and about |
| GET | `/patient/doctors/:id/availability` | Bookable slots; `from`, `to` (default next 14 days, max 90) |
| POST | `/appointments` | Book (`slot_id`) |
| GET | `/appointments/my` | Own appointments |
| POST | `/appointments/:id/cancel` | Cancel own appointment |

### Doctor (read-only)
| Method | Endpoint | Description |
|---|---|---|
| GET | `/doctor/schedule/today` | Today's appointments |
| GET | `/doctor/schedule?date=YYYY-MM-DD` | One day (today … today + 30) plus per-day booking counts for the whole window |

### Manager
| Method | Endpoint | Description |
|---|---|---|
| GET | `/manager/doctors` | All doctors; `q`, `status` (`all` / `active` / `inactive`) |
| POST | `/manager/doctors` | Create a doctor and their login |
| GET | `/manager/doctors/:id` | Doctor details incl. upcoming appointment count |
| PATCH | `/manager/doctors/:id` | Edit name, email, password, phone, designation, specialization, qualifications, about |
| PATCH | `/manager/doctors/:id/status` | Activate / deactivate |
| GET | `/manager/doctors/:id/slots?week_start=` | One week of slots |
| POST | `/manager/doctors/:id/slots/bulk` | Bulk-create slots |
| POST | `/manager/doctors/:id/slots/block-day` | Block every open slot on a day |
| GET | `/manager/doctors/:id/availability` | Bookable slots (for booking on a patient's behalf) |
| PATCH | `/manager/slots/:id` | Block / reopen a slot |
| DELETE | `/manager/slots/:id` | Delete an unbooked slot |
| GET | `/manager/appointments` | Search all appointments: `doctor_id`, `date` or `from`/`to`, `status`, `page`, `limit` |
| POST | `/manager/appointments` | Book for a patient |
| POST | `/manager/appointments/:id/cancel` | Cancel any appointment |
| GET | `/manager/patients?q=` | Search patients by name, email or phone |

## Environment variables

| Variable | Description | Default |
|---|---|---|
| `SECRET_KEY` | Flask secret; also keys the reset-code hash. **Required in production** | `dev-secret` |
| `JWT_SECRET_KEY` | JWT signing key. **Required in production** | `jwt-dev-secret` |
| `JWT_ACCESS_TOKEN_HOURS` | Token lifetime | `8` |
| `DATABASE_URL` | Database URL (`postgresql://…` or `postgres://…`). **Required in production** | `sqlite:///local.db` |
| `CORS_ORIGINS` | Allowed frontend origins, comma-separated, no trailing slash | local Vite ports |
| `CLINIC_TIMEZONE` | IANA timezone for slot dates and times | `Asia/Kolkata` |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` | Twilio credentials; WhatsApp is off if unset | – |
| `TWILIO_WHATSAPP_FROM` | WhatsApp sender, e.g. `+14155238886` (sandbox) | – |
| `TWILIO_CONFIRMATION_CONTENT_SID` | Approved template for confirmations. `{{1}}` patient, `{{2}}` doctor, `{{3}}` date, `{{4}}` time | plain text |
| `TWILIO_CANCELLATION_CONTENT_SID` | Approved template for cancellations (same variables) | plain text |
| `TWILIO_PASSWORD_RESET_CONTENT_SID` | Approved authentication template; `{{1}}` = code | plain text |
| `TWILIO_STATUS_CALLBACK_URL` | Public URL of `/webhooks/twilio/status` for delivery tracking | – |
| `RATELIMIT_ENABLED` | Turn rate limiting off with `false` | `true` |
| `RATELIMIT_LOGIN` / `RATELIMIT_REGISTER` / `RATELIMIT_BOOKING` | Limits per client | see `config.py` |
| `RATELIMIT_PASSWORD_FORGOT` / `RATELIMIT_PASSWORD_RESET` | Password-reset limits per IP | see `config.py` |
| `RATELIMIT_STORAGE_URI` | Limiter storage (use Redis if running several instances) | `memory://` |
| `TRUSTED_PROXY_HOPS` | Proxies in front of the app | `1` on Render, else `0` |

Without template SIDs, messages are sent as plain text. That works in the Twilio sandbox, and only within 24 hours of the recipient last messaging your number. Real patients need approved templates and your own WhatsApp sender.

## Deployment (Render + Neon)

`render.yaml` is a Render Blueprint:

1. Render → **New → Blueprint** → choose this repository.
2. Fill in the prompted values: `DATABASE_URL` (Neon), `CORS_ORIGINS` (your Vercel URL), and the Twilio settings. `SECRET_KEY` and `JWT_SECRET_KEY` are generated.
3. Each deploy runs `flask db upgrade`, then starts Gunicorn. Check `https://<service>.onrender.com/health`.
4. In Vercel, set `VITE_API_URL` to the Render URL and redeploy the frontend.

The service is in Render's Virginia region, next to the Neon database (`us-east-1`). On the free plan it sleeps after 15 minutes idle and takes 30–60 s to wake.

## Tests

```bash
pytest -q
```

Covers auth and roles, validation, booking and concurrency, slot management, doctor schedule, manager flows, WhatsApp sending and webhooks, password reset, rate limits and migrations. Migration tests also run against Postgres when `TEST_DATABASE_URL` is set; that database is wiped, so never point it at real data.

## Project layout

```
app.py                  entry point (loads .env, creates the app)
factory.py              app factory: config, CORS, proxy, extensions, routes
config.py               settings and production safety checks
routes.py               every endpoint and its role guard
cli.py                  operator commands
route_handlers/         controllers (auth, patient, doctor, manager, appointment, slot)
repositories/           database queries
models/                 SQLAlchemy models
services/               whatsapp_service.py, password_reset.py
utils/                  validation, decorators, time helpers, rate limiting, errors
migrations/             Alembic migrations
tests/                  pytest suite
render.yaml, Procfile   deployment
```

## License

MIT
