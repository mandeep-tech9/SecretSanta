# Tech9labs Secret Santa 2026

A full-stack starter application for employee registration, HR administration, fair Secret Santa allocation and private assignment lookup.

## Stack
- Frontend: React 18, Vite, Tailwind CSS, Lucide React
- API: FastAPI, SQLAlchemy
- Database: PostgreSQL in Docker Compose; SQLite for direct local development
- Email: SMTP (optional in local development)
- Deployment: Docker Compose + Nginx-ready frontend build

## Local setup

### PostgreSQL with Docker Compose
Copy `backend/.env.example` to `backend/.env`, set strong secrets and SMTP credentials, and create a root `.env` with `POSTGRES_PASSWORD` and `DOMAIN` before starting the stack. Point the domain's DNS A/AAAA records to the Docker host and allow inbound ports 80 and 443:
```bash
docker compose up --build
```
Compose serves the production frontend and API through Caddy. Caddy obtains and renews HTTPS certificates when `DOMAIN` is a public DNS name. `DOMAIN=localhost` is only for local development. PostgreSQL, Redis rate-limit storage, and Caddy data persist in named volumes. The API is not published directly to the internet.

For Microsoft 365 SMTP, use `smtp.office365.com`, port `587`, STARTTLS enabled, the authorized mailbox as `SMTP_USERNAME` and its credential as `SMTP_PASSWORD`; the tenant may need authenticated SMTP enabled for that mailbox. Google Workspace generally uses `smtp.gmail.com:587` with STARTTLS and an app password, or an approved relay. Do not commit `.env` files.

Administrative and OTP requests are limited per client IP (30/minute and 5/minute defaults) using Redis. Sensitive endpoint access records method, path, status, actor, client IP and timestamp in the `audit_logs` PostgreSQL table; request bodies and OTP values are not recorded.

### Direct local development

#### 1. Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```
Open API docs at http://localhost:8000/docs.

#### 2. Frontend
```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```
Open http://localhost:5173.

### HR sign-in
The current HR API still uses HTTP Basic authentication, configured by `ADMIN_EMAIL` and `ADMIN_PASSWORD`. SSO is not connected yet: it requires choosing Microsoft Entra ID or Google Workspace, registering the app in that tenant, and receiving the tenant/client IDs and redirect URL. Keep the admin API restricted until that identity integration is complete.

### Add employees
Use HR Admin > Employees to add employees, or POST to `/api/admin/employees` with Basic Auth. Each employee needs a unique employee ID and company email.

### Event lifecycle
1. Set the registration deadline in HR Admin > Event Settings.
2. Add/import the employee master list.
3. Employees register with employee ID, official email and preferences.
4. The scheduled backend job closes registration at the configured deadline and allocates automatically.
5. Employees request an email verification code to reveal their assignment in the portal.

For local testing, use the admin panel's **Allocate now** action. If SMTP is not configured, OTP codes and assignment emails are printed to the backend console. Never use console OTP delivery in production.

## Production checklist
- Use PostgreSQL and managed backups.
- Configure Microsoft Entra ID or Google Workspace SSO before production HR use.
- Set `DOMAIN` and DNS, and confirm Caddy can reach ports 80/443 for automatic TLS.
- Configure an authorized SMTP sender and verify delivery.
- Review audit log retention and access policy.
- Set a strong admin password and secret key; restrict HR access by role and network policy.
- Review privacy notice, retention period, and employee eligibility before launch.
- Test with dummy employees before importing the real employee master.

This is a deployable starter, not a pre-hosted live service. Hosting, domain, company SSO and mail credentials must be configured by your IT administrator.
