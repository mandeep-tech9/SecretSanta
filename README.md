# Tech9labs Secret Santa 2026

React/Vite frontend and FastAPI backend for employee registration, HR administration, Secret Santa allocation, and private assignment lookup.

## Deploy the frontend to Cloudflare Pages

This repository contains both the frontend and backend. In the Cloudflare Pages project settings, configure:

- Production branch: `main`
- Root directory: `frontend`
- Build command: `npm run build`
- Build output directory: `dist`
- Node.js version: `22.12.0` (also pinned in `frontend/.node-version`)

Set the Pages environment variable `API_ORIGIN` to the origin of the separately hosted FastAPI service, for example `https://api.example.com` (no path or trailing `/api`). The Pages Function in `frontend/functions/api` proxies `/api/*` requests to that service. Without `API_ORIGIN`, API calls return a clear `503` response.

Cloudflare Pages hosts the static frontend and Pages Functions; it does not run this repository's Docker Compose stack or FastAPI container. Deploy the backend separately with PostgreSQL and Redis, then set `API_ORIGIN` to the backend's public HTTPS origin. Set the backend `FRONTEND_ORIGIN` to the Pages site's custom domain if making direct browser calls to the API.

## Run locally

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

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

Compose runs PostgreSQL, Redis, the API, the built frontend, and Caddy. Point the domain to the host and permit inbound ports 80 and 443 for automatic HTTPS.

## Configuration

Copy `backend/.env.example` to `backend/.env`. Set unique admin and application secrets, company domain, SMTP host/port/sender and authorized credentials. Production SMTP, database, and rate-limit settings must be configured for the selected hosting provider. Never commit `.env` files.

The HR API currently uses HTTP Basic authentication. Configure company SSO before using it for production HR administration.
