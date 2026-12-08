from urllib.parse import unquote, urlparse

import asyncpg

from .config import settings

_connection_options = None


def configure_hyperdrive(binding):
    global _connection_options
    _connection_options = {
        "host": str(binding.host),
        "port": int(binding.port),
        "user": str(binding.user),
        "password": str(binding.password),
        "database": str(binding.database),
        "ssl": False,
    }


def _local_connection_options():
    parsed = urlparse(settings.database_url)
    return {
        "host": parsed.hostname or "localhost",
        "port": parsed.port or 5432,
        "user": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
        "database": (parsed.path or "/secret_santa").lstrip("/"),
        "ssl": False,
    }


async def connect():
    options = _connection_options or _local_connection_options()
    return await asyncpg.connect(
        **options,
        timeout=6,
        command_timeout=8,
        server_settings={"statement_timeout": "8000", "lock_timeout": "5000"},
    )


async def initialize_schema(connection):
    statements = (
        """CREATE TABLE IF NOT EXISTS employees (
            id BIGSERIAL PRIMARY KEY,
            employee_code VARCHAR(40) NOT NULL UNIQUE,
            name VARCHAR(160) NOT NULL,
            email VARCHAR(254) NOT NULL UNIQUE,
            department VARCHAR(120) NOT NULL DEFAULT '',
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS registrations (
            id BIGSERIAL PRIMARY KEY,
            employee_id BIGINT NOT NULL UNIQUE REFERENCES employees(id),
            gift_preference VARCHAR(100) NOT NULL DEFAULT 'Surprise me',
            notes TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS assignments (
            id BIGSERIAL PRIMARY KEY,
            giver_id BIGINT NOT NULL UNIQUE REFERENCES employees(id),
            recipient_id BIGINT NOT NULL UNIQUE REFERENCES employees(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS event_settings (
            id BIGSERIAL PRIMARY KEY,
            key VARCHAR(80) NOT NULL UNIQUE,
            value TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS lookup_codes (
            id BIGSERIAL PRIMARY KEY,
            employee_id BIGINT NOT NULL REFERENCES employees(id),
            code VARCHAR(10) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            used BOOLEAN NOT NULL DEFAULT FALSE
        )""",
        """CREATE TABLE IF NOT EXISTS audit_logs (
            id BIGSERIAL PRIMARY KEY,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            category VARCHAR(24) NOT NULL,
            method VARCHAR(10) NOT NULL,
            path VARCHAR(200) NOT NULL,
            status_code INTEGER NOT NULL,
            actor VARCHAR(254) NOT NULL DEFAULT 'anonymous',
            client_ip VARCHAR(64) NOT NULL DEFAULT 'unknown'
        )""",
        "CREATE INDEX IF NOT EXISTS ix_lookup_codes_employee_id ON lookup_codes(employee_id)",
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_occurred_at ON audit_logs(occurred_at)",
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_category ON audit_logs(category)",
    )
    for statement in statements:
        await connection.execute(statement)


async def get_db():
    try:
        connection = await connect()
    except Exception as exc:
        print(f"Hyperdrive connection failed: {type(exc).__name__}: {exc}")
        from fastapi import HTTPException
        raise HTTPException(503, "The database is temporarily unavailable. Please retry.") from exc
    try:
        yield connection
    finally:
        await connection.close()
