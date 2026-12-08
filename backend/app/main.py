from datetime import datetime, timedelta, timezone
import asyncio
from functools import wraps
from random import SystemRandom
from time import monotonic
import traceback
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from pydantic import ValidationError
from .config import settings
from . import database
from .database import Base, get_db
from .models import Employee, Registration, Assignment, EventSetting, LookupCode, AuditLog
from .schemas import RegisterIn, EmployeeIn, EmployeeBulkIn, DeadlineIn, OtpRequest, OtpVerify
from .security import require_admin, send_email, new_otp
_rate_limit_buckets = {}
_database_lock = asyncio.Lock()

def _serialize_database(endpoint):
    """Serialize synchronous SQLAlchemy work over Python Worker TCP sockets."""
    @wraps(endpoint)
    async def wrapped(*args, **kwargs):
        db = kwargs.get("db")
        async with _database_lock:
            try:
                return await endpoint(*args, **kwargs)
            except Exception:
                print(f"Database route failed ({endpoint.__name__}): {traceback.format_exc()}")
                raise
            finally:
                # FastAPI closes yield dependencies after the endpoint returns.
                # Close here too, while holding the lock, so a read transaction
                # cannot release its synchronous Hyperdrive socket concurrently.
                if db is not None:
                    db.close()
    return wrapped

def _remote_address(request):
    # Cloudflare supplies this header at the edge; use ASGI client IP locally.
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "unknown")

def _rate_limit(rate):
    count_text, period_text = rate.split("/", 1)
    maximum = int(count_text)
    unit = period_text.rstrip("s").lower()
    period = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}.get(unit)
    if not period:
        raise ValueError(f"Unsupported rate-limit period: {period_text}")

    def decorate(endpoint):
        @wraps(endpoint)
        async def wrapped(*args, **kwargs):
            request = kwargs.get("request")
            if request is None:
                request = next((arg for arg in args if isinstance(arg, Request)), None)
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

def get_deadline(db):
    row = db.scalar(select(EventSetting).where(EventSetting.key == "registration_deadline"))
    raw = row.value if row else settings.registration_deadline
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))

def is_allocated(db):
    return db.scalar(select(func.count(Assignment.id))) > 0

def allocate(db):
    if is_allocated(db): return {"status": "already_allocated", "count": db.scalar(select(func.count(Assignment.id)))}
    regs = db.scalars(select(Registration)).all()
    people = [db.get(Employee, r.employee_id) for r in regs]
    people = [p for p in people if p and p.active]
    if len(people) < 2: raise ValueError("At least two active registered employees are required.")
    recipients = people[:]
    rng = SystemRandom()
    # Sattolo's algorithm produces one cycle: no self-pairs and every recipient used once.
    for i in range(len(recipients) - 1, 0, -1):
        j = rng.randrange(i)
        recipients[i], recipients[j] = recipients[j], recipients[i]
    for giver, recipient in zip(people, recipients):
        db.add(Assignment(giver_id=giver.id, recipient_id=recipient.id))
    db.commit()
    for giver, recipient in zip(people, recipients):
        try:
            send_email(giver.email, f"Your Secret Santa assignment | {settings.event_name}", f"Hello {giver.name},\n\nYour Secret Santa recipient is: {recipient.name}\n\nKeep it a secret and enjoy the celebration!\n\nTech9labs HR Team")
        except Exception as exc:
            print(f"Assignment email failed for {giver.email}: {exc}")
    return {"status": "allocated", "count": len(people)}

def deadline_job():
    db = database.SessionLocal()
    try:
        if datetime.now(timezone.utc) >= get_deadline(db) and not is_allocated(db):
            try: allocate(db)
            except Exception as exc: print(f"Automatic allocation needs HR attention: {exc}")
    finally: db.close()

app = FastAPI(title=settings.app_name, version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin, "https://tech9labs-secret-santa.pages.dev"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def audit_sensitive_requests(request: Request, call_next):
    path = request.url.path
    category = "admin" if path.startswith("/api/admin/") else "otp" if path.startswith("/api/lookup/") else None
    response = await call_next(request)
    if category:
        authorization = request.headers.get("authorization", "")
        actor = "anonymous"
        if authorization.lower().startswith("basic "):
            import base64
            try: actor = base64.b64decode(authorization.split(" ", 1)[1]).decode().split(":", 1)[0][:254]
            except Exception: pass
        async with _database_lock:
            db = database.SessionLocal()
            try:
                db.add(AuditLog(category=category, method=request.method, path=path[:200], status_code=response.status_code, actor=actor, client_ip=_remote_address(request)))
                db.commit()
            except Exception:
                db.rollback()
            finally:
                db.close()
    return response

@app.get("/api/health")
def health(): return {"status": "ok", "app": settings.app_name}

@app.get("/api/event")
@_serialize_database
async def event(db: Session = Depends(get_db)):
    deadline = get_deadline(db)
    allocated = is_allocated(db)
    registered = db.scalar(select(func.count(Registration.id))) or 0
    eligible = db.scalar(select(func.count(Employee.id)).where(Employee.active == True)) or 0
    return {"name": settings.event_name, "deadline": deadline.isoformat(), "registration_open": datetime.now(timezone.utc) < deadline and not allocated, "allocated": allocated, "registered": registered, "eligible": eligible}

@app.post("/api/register")
@_serialize_database
async def register(payload: RegisterIn, db: Session = Depends(get_db)):
    if datetime.now(timezone.utc) >= get_deadline(db) or is_allocated(db): raise HTTPException(403, "Registration is closed.")
    if payload.email.split("@")[-1].lower() != settings.company_domain.lower(): raise HTTPException(400, "Use your official company email address.")
    employee = db.scalar(select(Employee).where(Employee.employee_code == payload.employee_code.strip().upper(), Employee.email == str(payload.email).lower(), Employee.active == True))
    if not employee: raise HTTPException(400, "Employee ID and official email do not match an active employee record.")
    if db.scalar(select(Registration).where(Registration.employee_id == employee.id)): raise HTTPException(409, "You have already registered.")
    db.add(Registration(employee_id=employee.id, gift_preference=payload.gift_preference, notes=payload.notes)); db.commit()
    return {"message": "Registration successful. Your assignment will be shared after registration closes."}

@app.post("/api/lookup/request-code")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def request_code(request: Request, payload: OtpRequest, db: Session = Depends(get_db)):
    employee = db.scalar(select(Employee).where(Employee.employee_code == payload.employee_code.strip().upper(), Employee.email == str(payload.email).lower(), Employee.active == True))
    if not employee: raise HTTPException(400, "Employee details could not be verified.")
    if not is_allocated(db): raise HTTPException(409, "Assignments are not available yet.")
    code = new_otp(); expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.add(LookupCode(employee_id=employee.id, code=code, expires_at=expires)); db.commit()
    send_email(employee.email, f"Your Secret Santa verification code | {settings.event_name}", f"Your one-time verification code is {code}. It expires in 10 minutes. Do not share it.")
    return {"message": "A verification code has been sent to your registered company email."}

@app.post("/api/lookup/verify")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def verify_code(request: Request, payload: OtpVerify, db: Session = Depends(get_db)):
    employee = db.scalar(select(Employee).where(Employee.employee_code == payload.employee_code.strip().upper(), Employee.email == str(payload.email).lower(), Employee.active == True))
    if not employee: raise HTTPException(400, "Employee details could not be verified.")
    code_row = db.scalar(select(LookupCode).where(LookupCode.employee_id == employee.id, LookupCode.code == payload.code, LookupCode.used == False).order_by(LookupCode.id.desc()))
    if not code_row or code_row.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc): raise HTTPException(400, "Invalid or expired verification code.")
    code_row.used = True; db.commit()
    assignment = db.scalar(select(Assignment).where(Assignment.giver_id == employee.id))
    recipient = db.get(Employee, assignment.recipient_id)
    return {"recipient_name": recipient.name, "recipient_address": recipient.home_address, "message": "Keep your assignment a secret!"}

@app.get("/api/admin/overview")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def overview(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count(Employee.id)).where(Employee.active == True)) or 0
    registered = db.scalar(select(func.count(Registration.id))) or 0
    allocated = db.scalar(select(func.count(Assignment.id))) or 0
    return {"total_employees": total, "registered": registered, "pending": max(total-registered, 0), "allocated": allocated, "allocation_complete": allocated > 0}

@app.get("/api/admin/employees")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def list_employees(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(Employee).order_by(Employee.name)).all()
    return [{"id": x.id, "employee_code": x.employee_code, "name": x.name, "email": x.email, "department": x.department, "active": x.active} for x in rows]

@app.post("/api/admin/employees")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def add_employee(request: Request, payload: EmployeeIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    code = payload.employee_code.strip().upper(); email = str(payload.email).lower()
    if db.scalar(select(Employee).where((Employee.employee_code == code) | (Employee.email == email))): raise HTTPException(409, "Employee ID or email already exists.")
    emp = Employee(employee_code=code, name=payload.name.strip(), email=email, department=payload.department, home_address=payload.home_address.strip(), active=payload.active)
    db.add(emp); db.commit(); db.refresh(emp)
    return {"id": emp.id, "employee_code": emp.employee_code, "name": emp.name, "email": emp.email, "department": emp.department, "active": emp.active}

@app.post("/api/admin/employees/bulk")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def add_employees_bulk(request: Request, payload: EmployeeBulkIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    existing = db.execute(select(Employee.employee_code, Employee.email)).all()
    existing_codes = {code.strip().upper() for code, _ in existing}
    existing_emails = {email.strip().lower() for _, email in existing}
    existing_employees = db.scalars(select(Employee)).all()
    employees_by_code = {item.employee_code.strip().upper(): item for item in existing_employees}
    employees_by_email = {item.email.strip().lower(): item for item in existing_employees}
    created = 0
    updated = 0
    skipped = 0
    errors = []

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
            existing_by_code = employees_by_code.get(code)
            existing_by_email = employees_by_email.get(email)
            if existing_by_code is not None and existing_by_email is not None and existing_by_code.id == existing_by_email.id:
                existing_by_code.home_address = employee.home_address.strip()
                updated += 1
                continue
            skipped += 1
            errors.append({"row": row_number, "reason": "Employee ID or email conflicts with a different directory record."})
            continue

        record = Employee(
            employee_code=code,
            name=employee.name.strip(),
            email=email,
            department=employee.department.strip(),
            home_address=employee.home_address.strip(),
            active=employee.active,
        )
        try:
            with db.begin_nested():
                db.add(record)
                db.flush()
        except IntegrityError:
            skipped += 1
            errors.append({"row": row_number, "reason": "Employee ID or email already exists."})
            continue

        existing_codes.add(code)
        existing_emails.add(email)
        employees_by_code[code] = record
        employees_by_email[email] = record
        created += 1

    if created or updated:
        db.commit()
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors}

@app.patch("/api/admin/settings/deadline")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def update_deadline(request: Request, payload: DeadlineIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    if is_allocated(db): raise HTTPException(409, "Deadline cannot be changed after allocation.")
    try: dt = datetime.fromisoformat(payload.registration_deadline.replace("Z", "+00:00"))
    except ValueError: raise HTTPException(400, "Provide a valid ISO date/time.")
    if dt <= datetime.now(timezone.utc): raise HTTPException(400, "Deadline must be in the future.")
    row = db.scalar(select(EventSetting).where(EventSetting.key == "registration_deadline")); row.value = dt.isoformat(); db.commit()
    return {"registration_deadline": row.value}

@app.post("/api/admin/allocate")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def allocate_now(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    if is_allocated(db): raise HTTPException(409, "Allocation has already been completed and is locked.")
    try: return allocate(db)
    except ValueError as exc: raise HTTPException(400, str(exc))

@app.get("/api/admin/registrations")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def list_registrations(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(Registration).order_by(Registration.created_at.desc())).all()
    result = []
    for r in rows:
        e = db.get(Employee, r.employee_id)
        result.append({"employee_code": e.employee_code, "name": e.name, "email": e.email, "department": e.department, "gift_preference": r.gift_preference, "registered_at": r.created_at.isoformat()})
    return result
