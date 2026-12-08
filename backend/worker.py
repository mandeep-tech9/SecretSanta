import asyncio
import traceback

from workers import Response, WorkerEntrypoint, asgi

from app import database
from app.config import settings
from app.main import app, deadline_job

_initialize_lock = asyncio.Lock()
_initialized = False


def _get(env, name, default=""):
    value = getattr(env, name, None)
    return default if value is None else str(value)


def _configure(env):
    database.configure_hyperdrive(env.HYPERDRIVE)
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


async def _initialize(env):
    global _initialized
    if _initialized:
        return
    async with _initialize_lock:
        if _initialized:
            return
        _configure(env)
        connection = await database.connect()
        try:
            await database.initialize_schema(connection)
            await connection.execute(
                """INSERT INTO event_settings(key, value) VALUES($1, $2)
                   ON CONFLICT(key) DO NOTHING""",
                "registration_deadline",
                settings.registration_deadline,
            )
        finally:
            await connection.close()
        _initialized = True


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        try:
            await _initialize(self.env)
            return await asgi.fetch(app, request.js_object, self.env)
        except Exception:
            print(f"Worker request setup failed: {traceback.format_exc()}")
            return Response.json({"detail": "The service is temporarily unavailable. Please retry."}, status=503)

    async def scheduled(self, controller, env, ctx):
        try:
            await _initialize(env if env is not None else self.env)
            await deadline_job()
        except Exception:
            print(f"Scheduled allocation check failed: {traceback.format_exc()}")
