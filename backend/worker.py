import asyncio
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.engine import URL
from workers import WorkerEntrypoint, asgi

from app import database
from app.config import settings
from app.main import app, deadline_job, _database_lock
from app.models import EventSetting

_initialized = False


def _get(env, name, default=""):
    value = getattr(env, name, None)
    return default if value is None else str(value)


def _configure(env):
    hd = env.HYPERDRIVE
    database_url = URL.create(
        "postgresql+pg8000",
        username=hd.user,
        password=hd.password,
        host=hd.host,
        port=int(hd.port),
        database=hd.database,
    ).render_as_string(hide_password=False)
    database.configure_database(database_url, worker=True)
    settings.database_url = database_url
    settings.app_name = _get(env, "APP_NAME", settings.app_name)
    settings.admin_email = _get(env, "ADMIN_EMAIL", settings.admin_email)
    settings.admin_password = _get(env, "ADMIN_PASSWORD")
    settings.company_domain = _get(env, "COMPANY_DOMAIN", settings.company_domain)
    settings.event_name = _get(env, "EVENT_NAME", settings.event_name)
    settings.registration_deadline = _get(env, "REGISTRATION_DEADLINE", settings.registration_deadline)
    settings.frontend_origin = _get(env, "FRONTEND_ORIGIN", settings.frontend_origin)
    settings.smtp_host = _get(env, "SMTP_HOST")
    settings.smtp_port = int(_get(env, "SMTP_PORT", "587"))
    settings.smtp_username = _get(env, "SMTP_USERNAME")
    settings.smtp_password = _get(env, "SMTP_PASSWORD")
    settings.smtp_from = _get(env, "SMTP_FROM", settings.smtp_from)
    settings.smtp_use_ssl = _get(env, "SMTP_USE_SSL", "false").lower() == "true"
    settings.smtp_starttls = _get(env, "SMTP_STARTTLS", "true").lower() == "true"
    settings.email_provider = _get(env, "EMAIL_PROVIDER")
    settings.ms_tenant_id = _get(env, "MS_TENANT_ID")
    settings.ms_client_id = _get(env, "MS_CLIENT_ID")
    settings.ms_client_secret = _get(env, "MS_CLIENT_SECRET")
    settings.resend_api_key = _get(env, "RESEND_API_KEY")
    settings.fixed_pairs = _get(env, "FIXED_PAIRS", settings.fixed_pairs)
    settings.gift_budget = int(_get(env, "GIFT_BUDGET", str(settings.gift_budget)))
    settings.secret_key = _get(env, "SECRET_KEY", settings.secret_key)


async def _initialize(env):
    global _initialized
    if _initialized:
        return
    # Uses the request-safe lock (asyncio.Lock can jam across Worker requests).
    async with _database_lock():
        if _initialized:
            return
        _configure(env)
        database.Base.metadata.create_all(bind=database.engine)
        with database.engine.begin() as connection:
            connection.execute(text("ALTER TABLE employees ADD COLUMN IF NOT EXISTS home_address VARCHAR(500) NOT NULL DEFAULT ''"))
            connection.execute(text("ALTER TABLE lookup_codes ADD COLUMN IF NOT EXISTS purpose VARCHAR(20) NOT NULL DEFAULT 'lookup'"))
        db = database.SessionLocal()
        try:
            if not db.scalar(select(EventSetting).where(EventSetting.key == "registration_deadline")):
                db.add(EventSetting(key="registration_deadline", value=settings.registration_deadline))
                db.commit()
        finally:
            db.close()
        _initialized = True


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        await _initialize(self.env)
        return await asgi.fetch(app, request.js_object, self.env)

    async def scheduled(self, controller, env, ctx):
        await _initialize(env if env is not None else self.env)
        async with _database_lock():
            await deadline_job()
