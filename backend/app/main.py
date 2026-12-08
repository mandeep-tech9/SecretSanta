import base64
from datetime import datetime, timedelta, timezone
from functools import wraps
from random import SystemRandom
from time import monotonic
import traceback

import asyncpg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import database
from .config import settings
from .schemas import EmployeeBulkIn, EmployeeIn, DeadlineIn, OtpRequest, OtpVerify, RegisterIn
from .security import new_otp, require_admin, send_email

_rate_limit_buckets = {}


def _remote_address(request):
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "unknown")


def _rate_limit(rate):
    count_text, period_text = rate.split("/", 1)
    maximum = int(count_text)
    period = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}.get(period_text.rstrip("s").lower())
    if not period:
        raise ValueError(f"Unsupported rate-limit period: {period_text}")

    def decorate(endpoint):
        @wraps(endpoint)
        async def wrapped(*args, **kwargs):
            request = kwargs.get("request") or next((arg for arg in args if isinstance(arg, Request)), None)
            if request is None:
                raise RuntimeError("Rate-limited endpoint must accept a Request parameter")
            now = monotonic()
            bucket_start = int(now // period) * period
            key = (endpoint.__name__, _remote_address(request))
            previous = _rate_limit_buckets.get(key)
            used = previous[1] if previous and previous[0] == bucket_start else 0
            if used >= maximum:
                retry_after = max(1, int(bucket_start + period - now))
                raise HTTPException(429, "Rate limit exceeded.", headers={"Retry-After": str(retry_after)})
            _rate_limit_buckets[key] = (bucket_start, used + 1)
            if len(_rate_limit_buckets) > 10000:
                expired_before = bucket_start - period
                for bucket_key, (start, _) in list(_rate_limit_buckets.items()):
                    if start < expired_before:
                        _rate_limit_buckets.pop(bucket_key, None)
                while len(_rate_limit_buckets) > 10000:
                    _rate_limit_buckets.pop(next(iter(_rate_limit_buckets)))
            return await endpoint(*args, **kwargs)
        return wrapped
    return decorate


async def get_deadline(connection):
    row = await connection.fetchrow("SELECT value FROM event_settings WHERE key = $1", "registration_deadline")
    raw = row["value"] if row else settings.registration_deadline
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


async def is_allocated(connection):
    return (await connection.fetchval("SELECT EXISTS(SELECT 1 FROM assignments)")) is True


async def allocate(connection):
    emails = []
    async with connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock($1)", 20261208)
        count = await connection.fetchval("SELECT COUNT(*) FROM assignments")
        if count:
            return {"status": "already_allocated", "count": count}

        records = await connection.fetch(
            """SELECT e.id, e.name, e.email
               FROM registrations r JOIN employees e ON e.id = r.employee_id
               WHERE e.active = TRUE ORDER BY r.id"""
        )
        people = list(records)
        if len(people) < 2:
            raise ValueError("At least two active registered employees are required.")

        recipients = people[:]
        rng = SystemRandom()
        for index in range(len(recipients) - 1, 0, -1):
            swap = rng.randrange(index)
            recipients[index], recipients[swap] = recipients[swap], recipients[index]
        for giver, recipient in zip(people, recipients):
            await connection.execute(
                "INSERT INTO assignments(giver_id, recipient_id, created_at) VALUES($1, $2, NOW())",
                giver["id"], recipient["id"],
            )
            emails.append((giver["email"], giver["name"], recipient["name"]))

    for email, name, recipient_name in emails:
        try:
            send_email(
                email,
                f"Your Secret Santa assignment | {settings.event_name}",
                f"Hello {name},\n\nYour Secret Santa recipient is: {recipient_name}\n\nKeep it a secret and enjoy the celebration!\n\nTech9labs HR Team",
            )
        except Exception as exc:
            print(f"Assignment email failed for {email}: {exc}")
    return {"status": "allocated", "count": len(emails)}


async def deadline_job():
    connection = await database.connect()
    try:
        if datetime.now(timezone.utc) >= await get_deadline(connection) and not await is_allocated(connection):
            try:
                result = await allocate(connection)
                if result["status"] == "allocated":
                    print(f"Automatic allocation completed for {result['count']} participants.")
            except ValueError as exc:
                print(f"Automatic allocation needs HR attention: {exc}")
    finally:
        await connection.close()


app = FastAPI(title=settings.app_name, version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin, "https://tech9labs-secret-santa.pages.dev"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    print(f"Unhandled API error on {request.method} {request.url.path}: {traceback.format_exc()}")
    return JSONResponse(status_code=500, content={"detail": "Internal server error. Please retry."})


@app.middleware("http")
async def audit_sensitive_requests(request: Request, call_next):
    path = request.url.path
    category = "admin" if path.startswith("/api/admin/") else "otp" if path.startswith("/api/lookup/") else None
    response = await call_next(request)
    if category:
        authorization = request.headers.get("authorization", "")
        actor = "anonymous"
        if authorization.lower().startswith("basic "):
            try:
                actor = base64.b64decode(authorization.split(" ", 1)[1]).decode().split(":", 1)[0][:254]
            except Exception:
                pass
        connection = None
        try:
            connection = await database.connect()
            await connection.execute(
                """INSERT INTO audit_logs(occurred_at, category, method, path, status_code, actor, client_ip)
                   VALUES(NOW(), $1, $2, $3, $4, $5, $6)""",
                category, request.method, path[:200], response.status_code, actor, _remote_address(request),
            )
        except Exception as exc:
            print(f"Audit log write failed: {type(exc).__name__}: {exc}")
        finally:
            if connection is not None:
                await connection.close()
    return response


@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.app_name}


@app.get("/api/event")
async def event(connection=Depends(database.get_db)):
    deadline = await get_deadline(connection)
    allocated = await is_allocated(connection)
    registered = await connection.fetchval("SELECT COUNT(*) FROM registrations") or 0
    eligible = await connection.fetchval("SELECT COUNT(*) FROM employees WHERE active = TRUE") or 0
    return {
        "name": settings.event_name,
        "deadline": deadline.isoformat(),
        "registration_open": datetime.now(timezone.utc) < deadline and not allocated,
        "allocated": allocated,
        "registered": registered,
        "eligible": eligible,
    }


@app.post("/api/register")
async def register(payload: RegisterIn, connection=Depends(database.get_db)):
    if datetime.now(timezone.utc) >= await get_deadline(connection) or await is_allocated(connection):
        raise HTTPException(403, "Registration is closed.")
    email = str(payload.email).lower()
    if email.split("@")[-1] != settings.company_domain.lower():
        raise HTTPException(400, "Use your official company email address.")
    employee = await connection.fetchrow(
        """SELECT id FROM employees WHERE employee_code = $1 AND email = $2 AND active = TRUE""",
        payload.employee_code.strip().upper(), email,
    )
    if not employee:
        raise HTTPException(400, "Employee ID and official email do not match an active employee record.")
    try:
        await connection.execute(
            "INSERT INTO registrations(employee_id, gift_preference, notes, created_at) VALUES($1, $2, $3, NOW())",
            employee["id"], payload.gift_preference, payload.notes,
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, "You have already registered.") from exc
    return {"message": "Registration successful. Your assignment will be shared after registration closes."}


@app.post("/api/lookup/request-code")
@_rate_limit(settings.rate_limit_otp)
async def request_code(request: Request, payload: OtpRequest, connection=Depends(database.get_db)):
    employee = await connection.fetchrow(
        """SELECT id, email FROM employees WHERE employee_code = $1 AND email = $2 AND active = TRUE""",
        payload.employee_code.strip().upper(), str(payload.email).lower(),
    )
    if not employee:
        raise HTTPException(400, "Employee details could not be verified.")
    if not await is_allocated(connection):
        raise HTTPException(409, "Assignments are not available yet.")
    code = new_otp()
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    await connection.execute(
        "INSERT INTO lookup_codes(employee_id, code, expires_at) VALUES($1, $2, $3)",
        employee["id"], code, expires,
    )
    send_email(
        employee["email"],
        f"Your Secret Santa verification code | {settings.event_name}",
        f"Your one-time verification code is {code}. It expires in 10 minutes. Do not share it.",
    )
    return {"message": "A verification code has been sent to your registered company email."}


@app.post("/api/lookup/verify")
@_rate_limit(settings.rate_limit_otp)
async def verify_code(request: Request, payload: OtpVerify, connection=Depends(database.get_db)):
    email = str(payload.email).lower()
    employee = await connection.fetchrow(
        """SELECT id FROM employees WHERE employee_code = $1 AND email = $2 AND active = TRUE""",
        payload.employee_code.strip().upper(), email,
    )
    if not employee:
        raise HTTPException(400, "Employee details could not be verified.")
    async with connection.transaction():
        code_row = await connection.fetchrow(
            """SELECT id, expires_at FROM lookup_codes
               WHERE employee_id = $1 AND code = $2 AND used = FALSE
               ORDER BY id DESC LIMIT 1 FOR UPDATE""",
            employee["id"], payload.code,
        )
        if not code_row or code_row["expires_at"] < datetime.now(timezone.utc):
            raise HTTPException(400, "Invalid or expired verification code.")
        await connection.execute("UPDATE lookup_codes SET used = TRUE WHERE id = $1", code_row["id"])
        assignment = await connection.fetchrow("SELECT recipient_id FROM assignments WHERE giver_id = $1", employee["id"])
        if not assignment:
            raise HTTPException(409, "No assignment is available for this employee.")
        recipient = await connection.fetchrow("SELECT name FROM employees WHERE id = $1", assignment["recipient_id"])
    return {"recipient_name": recipient["name"], "message": "Keep your assignment a secret!"}


@app.get("/api/admin/overview")
@_rate_limit(settings.rate_limit_admin)
async def overview(request: Request, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    total = await connection.fetchval("SELECT COUNT(*) FROM employees WHERE active = TRUE") or 0
    registered = await connection.fetchval("SELECT COUNT(*) FROM registrations") or 0
    allocated = await connection.fetchval("SELECT COUNT(*) FROM assignments") or 0
    return {
        "total_employees": total,
        "registered": registered,
        "pending": max(total - registered, 0),
        "allocated": allocated,
        "allocation_complete": allocated > 0,
    }


@app.get("/api/admin/employees")
@_rate_limit(settings.rate_limit_admin)
async def list_employees(request: Request, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    rows = await connection.fetch(
        """SELECT id, employee_code, name, email, department, active
           FROM employees ORDER BY name"""
    )
    return [dict(row) for row in rows]


@app.post("/api/admin/employees")
@_rate_limit(settings.rate_limit_admin)
async def add_employee(request: Request, payload: EmployeeIn, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    row = await connection.fetchrow(
        """INSERT INTO employees(employee_code, name, email, department, active, created_at)
           VALUES($1, $2, $3, $4, $5, NOW())
           ON CONFLICT DO NOTHING
           RETURNING id, employee_code, name, email, department, active""",
        payload.employee_code.strip().upper(), payload.name.strip(), str(payload.email).lower(),
        payload.department.strip(), payload.active,
    )
    if not row:
        raise HTTPException(409, "Employee ID or email already exists.")
    return dict(row)


@app.post("/api/admin/employees/bulk")
@_rate_limit(settings.rate_limit_admin)
async def add_employees_bulk(request: Request, payload: EmployeeBulkIn, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    existing = await connection.fetch("SELECT employee_code, email FROM employees")
    existing_codes = {row["employee_code"].strip().upper() for row in existing}
    existing_emails = {row["email"].strip().lower() for row in existing}
    created = 0
    skipped = 0
    errors = []

    async with connection.transaction():
        for row_number, values in enumerate(payload.employees, start=1):
            try:
                employee = EmployeeIn.model_validate(values)
            except ValidationError as exc:
                skipped += 1
                details = [f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in exc.errors()]
                errors.append({"row": row_number, "reason": "; ".join(details)})
                continue

            code = employee.employee_code.strip().upper()
            email = str(employee.email).strip().lower()
            if code in existing_codes or email in existing_emails:
                skipped += 1
                errors.append({"row": row_number, "reason": "Employee ID or email already exists (in the directory or this file)."})
                continue
            row = await connection.fetchrow(
                """INSERT INTO employees(employee_code, name, email, department, active, created_at)
                   VALUES($1, $2, $3, $4, $5, NOW())
                   ON CONFLICT DO NOTHING
                   RETURNING id""",
                code, employee.name.strip(), email, employee.department.strip(), employee.active,
            )
            if not row:
                skipped += 1
                errors.append({"row": row_number, "reason": "Employee ID or email already exists."})
                continue
            existing_codes.add(code)
            existing_emails.add(email)
            created += 1

    return {"created": created, "skipped": skipped, "errors": errors}


@app.patch("/api/admin/settings/deadline")
@_rate_limit(settings.rate_limit_admin)
async def update_deadline(request: Request, payload: DeadlineIn, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    if await is_allocated(connection):
        raise HTTPException(409, "Deadline cannot be changed after allocation.")
    try:
        deadline = datetime.fromisoformat(payload.registration_deadline.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(400, "Provide a valid ISO date/time.") from exc
    if deadline <= datetime.now(timezone.utc):
        raise HTTPException(400, "Deadline must be in the future.")
    row = await connection.fetchrow(
        """INSERT INTO event_settings(key, value) VALUES($1, $2)
           ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value RETURNING value""",
        "registration_deadline", deadline.isoformat(),
    )
    return {"registration_deadline": row["value"]}


@app.post("/api/admin/allocate")
@_rate_limit(settings.rate_limit_admin)
async def allocate_now(request: Request, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    if await is_allocated(connection):
        raise HTTPException(409, "Allocation has already been completed and is locked.")
    try:
        result = await allocate(connection)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return result


@app.get("/api/admin/registrations")
@_rate_limit(settings.rate_limit_admin)
async def list_registrations(request: Request, _: str = Depends(require_admin), connection=Depends(database.get_db)):
    rows = await connection.fetch(
        """SELECT e.employee_code, e.name, e.email, e.department,
                  r.gift_preference, r.created_at AS registered_at
           FROM registrations r JOIN employees e ON e.id = r.employee_id
           ORDER BY r.created_at DESC"""
    )
    result = [dict(row) for row in rows]
    for row in result:
        row["registered_at"] = row["registered_at"].isoformat()
    return result
