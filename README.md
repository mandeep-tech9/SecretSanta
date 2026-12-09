# Tech9labs Secret Santa 2026

React/Vite frontend and FastAPI backend for employee registration, HR administration, Secret Santa allocation, and private assignment lookup.

## Cloudflare deployment

This repository contains both the frontend and backend. In the Cloudflare Pages project settings, configure:

- Production branch: `main`
- Root directory: `frontend`
- Build command: `npm run build`
- Build output directory: `dist`
- Node.js version: `22.12.0` (also pinned in `frontend/.node-version`)

The frontend is deployed to Cloudflare Pages. The FastAPI backend runs as a Python Worker in `backend/`, connects to Neon PostgreSQL through the `HYPERDRIVE` binding, and runs the deadline allocation check on a one-minute Cron Trigger. The Pages Function in `frontend/functions/api` proxies `/api/*` requests to the Worker.

Configure the Worker secrets `ADMIN_PASSWORD` and `SECRET_KEY` in Cloudflare, plus the email secrets below.

### Email (OTP codes and assignment notices)

Python Workers cannot send mail over SMTP, so the Worker sends email over HTTPS. Configure **one** of:

- **Microsoft Graph (recommended for Microsoft 365):** in Entra ID, register an app, add the *Application* permission `Mail.Send` for Microsoft Graph, grant admin consent, and create a client secret. Then set the Worker secrets `MS_TENANT_ID`, `MS_CLIENT_ID`, and `MS_CLIENT_SECRET`. Mail is sent as `SMTP_FROM` (for example `hr@tech9labs.com`), which must be an existing mailbox. Optionally restrict the app to that mailbox with an Exchange application access policy.
- **Resend:** verify the `tech9labs.com` domain in Resend and set the Worker secret `RESEND_API_KEY`.

Example: `npx wrangler secret put MS_CLIENT_SECRET`. The provider is detected automatically, or you can force it with `EMAIL_PROVIDER=graph|resend`.

Configure the remaining Worker secrets in Cloudflare. Keep them out of source control. Add `API_ORIGIN` to the Pages production environment variables with the Worker's `workers.dev` origin (no path or trailing slash). PostgreSQL tables are created on the first Worker request against the empty Neon database.

## Run locally

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -e .
copy .env.example .env
cd ..
docker compose up -d db
cd backend
uvicorn app.main:app --reload --port 8000
```

The local backend uses the PostgreSQL service from Docker Compose. The SQLite copy utility is only needed if a future deployment has existing SQLite records; this deployment starts with a fresh PostgreSQL database.

### Frontend

```bash
cd frontend
npm ci
npm run dev
```

The Vite development server proxies `/api` to `http://localhost:8000`.

## Docker Compose

For a single-host deployment, configure `backend/.env` and a root `.env` with a strong `POSTGRES_PASSWORD` and `DOMAIN`, then run:

```bash
docker compose up --build
```

Compose runs PostgreSQL, the API, the built frontend, and Caddy. Point the domain to the host and permit inbound ports 80 and 443 for automatic HTTPS.

## Configuration

Copy `backend/.env.example` to `backend/.env`. Set unique admin and application secrets, company domain, SMTP host/port/sender and authorized credentials. Configure production email and database access for the selected hosting provider. Never commit `.env` files.

The HR API currently uses HTTP Basic authentication. Configure company SSO before using it for production HR administration.
