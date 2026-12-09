from datetime import datetime, timedelta, timezone
import asyncio
from functools import wraps
from random import SystemRandom
from time import monotonic
import traceback
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
import hmac, secrets
from urllib import parse as urlparse
from sqlalchemy.orm import Session
from sqlalchemy import select, func, delete, or_
from sqlalchemy.exc import IntegrityError
from pydantic import ValidationError
from .config import settings
from . import database
from .database import Base, get_db
from .models import Employee, Registration, Assignment, EventSetting, LookupCode, AuditLog
from .schemas import RegisterIn, EmployeeIn, EmployeeBulkIn, DeadlineIn, OtpRequest, OtpVerify, ResetIn, MicrosoftTokenIn, RegistrationAuthIn, RegistrationUpdateIn
from .security import require_admin, new_otp
from .mailer import send_email, EmailError
from .email_templates import assignment_email, code_email
from . import ms_auth
_rate_limit_buckets = {}

class _LockState:
    held_since = None
    owner = None

_lock_state = _LockState()

class _database_lock:
    """Database mutex that is safe across Cloudflare Worker requests.

    Usage: ``async with _database_lock():``

    asyncio.Lock wakes a waiter through a callback scheduled by the *releasing*
    request. Workers cancel a request's pending callbacks when it finishes, so the
    waiter never wakes, the lock stays jammed and every later DB request hangs
    ("Worker's code had hung"). Here each waiter polls on its own timer, and a
    holder whose request was killed mid-way is treated as stale after a timeout.
    """
    STALE_AFTER = 30.0
    WAIT_LIMIT = 25.0

    def __init__(self):
        self.token = object()

    async def __aenter__(self):
        started = monotonic()
        while _lock_state.held_since is not None and monotonic() - _lock_state.held_since < self.STALE_AFTER:
            if monotonic() - started > self.WAIT_LIMIT:
                raise HTTPException(503, "The server is busy. Please try again in a moment.")
            await asyncio.sleep(0.02)
        _lock_state.held_since, _lock_state.owner = monotonic(), self.token
        return self

    async def __aexit__(self, *exc):
        if _lock_state.owner is self.token:
            _lock_state.held_since, _lock_state.owner = None, None
        return False

def _serialize_database(endpoint):
    """Serialize synchronous SQLAlchemy work over Python Worker TCP sockets."""
    @wraps(endpoint)
    async def wrapped(*args, **kwargs):
        db = kwargs.get("db")
        async with _database_lock():
            try:
                return await endpoint(*args, **kwargs)
            except HTTPException:
                raise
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

def set_deadline(db, dt):
    row = db.scalar(select(EventSetting).where(EventSetting.key == "registration_deadline"))
    if row is None:
        row = EventSetting(key="registration_deadline", value=dt.isoformat()); db.add(row)
    else:
        row.value = dt.isoformat()
    return row

def parse_future_deadline(raw):
    try: dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError: raise HTTPException(400, "Provide a valid ISO date/time.")
    if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
    if dt <= datetime.now(timezone.utc): raise HTTPException(400, "Deadline must be in the future.")
    return dt

def fixed_pins(people):
    """Backend-only fixed pairs from settings.fixed_pairs, formatted as
    "GIVER:RECIPIENT,..." where each side is an employee code or email.
    Invalid, duplicate or unregistered entries are silently ignored."""
    by_code = {p.employee_code.upper(): p.id for p in people}
    by_code.update({p.email.upper(): p.id for p in people})
    pins, used_recipients = {}, set()
    for item in settings.fixed_pairs.split(","):
        giver_code, _, recipient_code = item.strip().upper().partition(":")
        g, r = by_code.get(giver_code.strip()), by_code.get(recipient_code.strip())
        if g and r and g != r and g not in pins and r not in used_recipients:
            pins[g] = r; used_recipients.add(r)
    return pins

def find_employee(db, employee_code, email):
    """Email identifies the employee; an Employee ID is optional but must match if given."""
    query = select(Employee).where(Employee.email == str(email).strip().lower(), Employee.active == True)
    if employee_code and employee_code.strip():
        query = query.where(Employee.employee_code == employee_code.strip().upper())
    return db.scalar(query)

def employee_json(x):
    return {"id": x.id, "employee_code": x.employee_code, "name": x.name, "email": x.email, "department": x.department, "home_address": x.home_address, "active": x.active}

async def issue_code(db, employee, purpose, subject, body_intro):
    code = new_otp(); expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.add(LookupCode(employee_id=employee.id, code=code, expires_at=expires, purpose=purpose)); db.commit()
    try:
        text, html = code_email(employee.name, body_intro, code)
        await send_email(employee.email, subject, text, html)
    except EmailError as exc:
        print(f"Verification email failed for {employee.email}: {exc}")
        raise HTTPException(502, "We could not send the verification email right now. Please try again in a few minutes or contact HR.")

def consume_code(db, employee, purpose, code):
    code_row = db.scalar(select(LookupCode).where(LookupCode.employee_id == employee.id, LookupCode.purpose == purpose, LookupCode.code == code.strip(), LookupCode.used == False).order_by(LookupCode.id.desc()))
    if not code_row or code_row.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        raise HTTPException(400, "Invalid or expired verification code.")
    code_row.used = True

async def allocate(db):
    if is_allocated(db): return {"status": "already_allocated", "count": db.scalar(select(func.count(Assignment.id)))}
    regs = db.scalars(select(Registration)).all()
    people = [db.get(Employee, r.employee_id) for r in regs]
    people = [p for p in people if p and p.active]
    if len(people) < 2: raise ValueError("At least two active registered employees are required.")
    by_id = {p.id: p for p in people}
    # Build chains (A->B->C...) and arrange them in a random ring. A ring is one
    # cycle: nobody gifts themselves and everyone gives and receives once.
    def build_chains(pins):
        pinned_recipients, chains, seen = set(pins.values()), [], set()
        for p in people:
            if p.id in pinned_recipients: continue
            chain, current = [], p.id
            while current is not None and current not in seen:
                seen.add(current); chain.append(current); current = pins.get(current)
            chains.append(chain)
        return chains if len(seen) == len(people) else None
    chains = build_chains(fixed_pins(people)) or build_chains({})
    SystemRandom().shuffle(chains)
    ring = [by_id[i] for chain in chains for i in chain]
    people, recipients = ring, ring[1:] + ring[:1]
    for giver, recipient in zip(people, recipients):
        db.add(Assignment(giver_id=giver.id, recipient_id=recipient.id))
    db.commit()
    reg_by_employee = {r.employee_id: r for r in regs}
    email_failures = 0
    for giver, recipient in zip(people, recipients):
        try:
            recipient_reg = reg_by_employee.get(recipient.id)
            text, html = assignment_email(
                giver.name, recipient.name, recipient.home_address,
                recipient_reg.gift_preference if recipient_reg else "",
                (recipient_reg.notes or "") if recipient_reg else "",
            )
            await send_email(giver.email, f"\U0001F381 Your Secret Santa assignment | {settings.event_name}", text, html)
        except Exception as exc:
            email_failures += 1
            print(f"Assignment email failed for {giver.email}: {exc}")
    return {"status": "allocated", "count": len(people), "email_failures": email_failures}

async def deadline_job():
    db = database.SessionLocal()
    try:
        if datetime.now(timezone.utc) >= get_deadline(db) and not is_allocated(db):
            try: await allocate(db)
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
        async with _database_lock():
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
    return {"name": settings.event_name, "deadline": deadline.isoformat(), "registration_open": datetime.now(timezone.utc) < deadline and not allocated, "allocated": allocated, "registered": registered, "eligible": eligible, "microsoft_login": ms_auth.enabled()}

def microsoft_email(ms_token, expected_email=None):
    claims = ms_auth.verify(ms_token, "ms")
    if not claims: raise HTTPException(401, "Your Microsoft sign-in has expired. Please sign in again.")
    if expected_email is not None and claims["email"] != str(expected_email).strip().lower():
        raise HTTPException(400, "The email does not match your Microsoft account.")
    return claims["email"]

def reveal_for(db, employee):
    assignment = db.scalar(select(Assignment).where(Assignment.giver_id == employee.id))
    if not assignment: raise HTTPException(404, "You are not part of this year's Secret Santa draw. Please contact HR.")
    recipient = db.get(Employee, assignment.recipient_id)
    return {"recipient_name": recipient.name, "recipient_address": recipient.home_address, "message": "Keep your assignment a secret!"}

@app.get("/api/auth/microsoft/start")
async def microsoft_start(purpose: str = "register"):
    if not ms_auth.enabled(): raise HTTPException(503, "Sign in with Microsoft is not configured.")
    purpose = purpose if purpose in ("register", "lookup") else "register"
    nonce = secrets.token_urlsafe(16)
    state = ms_auth.sign({"kind": "state", "purpose": purpose, "nonce": nonce}, 600)
    response = RedirectResponse(ms_auth.authorize_url(state, nonce), status_code=302)
    response.set_cookie("ms_nonce", nonce, max_age=600, httponly=True, secure=True, samesite="lax", path="/api/auth")
    return response

@app.get("/api/auth/microsoft/callback")
async def microsoft_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    st = ms_auth.verify(state, "state")
    page = st["purpose"] if st else "register"
    def back(params):
        response = RedirectResponse(settings.frontend_origin.rstrip("/") + "/#" + urlparse.urlencode({**params, "page": page}), status_code=302)
        response.delete_cookie("ms_nonce", path="/api/auth")
        return response
    if error or not st or not code:
        return back({"ms_error": "Microsoft sign-in was cancelled or could not be completed."})
    if not hmac.compare_digest(request.cookies.get("ms_nonce", ""), st["nonce"]):
        return back({"ms_error": "Your sign-in session expired. Please try again."})
    try:
        email = await ms_auth.exchange_code(code, st["nonce"])
    except Exception as exc:
        print(f"Microsoft sign-in failed: {exc}")
        return back({"ms_error": "Microsoft sign-in failed. Please try again or use the email code."})
    if email.split("@")[-1] != settings.company_domain.lower():
        return back({"ms_error": "Please sign in with your Tech9labs Microsoft account."})
    return back({"ms": ms_auth.sign({"kind": "ms", "email": email}, 1800), "ms_email": email})

def registration_employee(db, email):
    if datetime.now(timezone.utc) >= get_deadline(db) or is_allocated(db): raise HTTPException(403, "Registration is closed.")
    if str(email).split("@")[-1].lower() != settings.company_domain.lower(): raise HTTPException(400, "Use your official company email address.")
    # Registration identifies the employee by verified company email only.
    employee = find_employee(db, "", email)
    if not employee: raise HTTPException(400, "This email does not match an active employee in the HR directory.")
    return employee

def registration_of(db, employee_id):
    return db.scalar(select(Registration).where(Registration.employee_id == employee_id))

def verify_registration_owner(db, employee, payload):
    """Accept either a Sign in with Microsoft token or the emailed code."""
    if payload.ms_token:
        microsoft_email(payload.ms_token, payload.email)
    elif payload.code:
        consume_code(db, employee, "register", payload.code)
    else:
        raise HTTPException(400, "Verify your email with a code or sign in with Microsoft.")

@app.post("/api/register/request-code")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def register_request_code(request: Request, payload: OtpRequest, db: Session = Depends(get_db)):
    employee = registration_employee(db, payload.email)
    if registration_of(db, employee.id):
        await issue_code(db, employee, "register", f"Manage your registration | {settings.event_name}", "Use the code below to update or withdraw your Secret Santa registration.")
        return {"already_registered": True, "message": "You are already registered. We sent a verification code to your company email: enter it to update your preferences or withdraw."}
    await issue_code(db, employee, "register", f"Confirm your registration | {settings.event_name}", "Use the code below to confirm your Secret Santa registration.")
    return {"already_registered": False, "message": "A verification code has been sent to your company email. Enter it to confirm your registration."}

@app.post("/api/register")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def register(request: Request, payload: RegisterIn, db: Session = Depends(get_db)):
    employee = registration_employee(db, payload.email)
    verify_registration_owner(db, employee, payload)
    # Upsert: a repeated submit (double click, or a retried request whose first
    # attempt already committed) updates the registration instead of failing.
    existing = registration_of(db, employee.id)
    if existing is None:
        try:
            db.add(Registration(employee_id=employee.id, gift_preference=payload.gift_preference, notes=payload.notes)); db.commit()
            return {"updated": False, "message": "Registration successful. Your assignment will be shared after registration closes."}
        except IntegrityError:
            # A concurrent request registered this employee first.
            db.rollback()
            verify_registration_owner(db, employee, payload)
            existing = registration_of(db, employee.id)
    existing.gift_preference = payload.gift_preference; existing.notes = payload.notes; db.commit()
    return {"updated": True, "message": "Your registration is confirmed and your preferences have been updated."}

@app.post("/api/register/withdraw")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def withdraw_registration(request: Request, payload: RegistrationAuthIn, db: Session = Depends(get_db)):
    employee = registration_employee(db, payload.email)
    existing = registration_of(db, employee.id)
    if existing is None: raise HTTPException(404, "You are not registered for this year's Secret Santa.")
    verify_registration_owner(db, employee, payload)
    db.delete(existing); db.commit()
    return {"message": "Your registration has been withdrawn. You can register again any time before the deadline."}

@app.post("/api/register/me")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def my_registration(request: Request, payload: MicrosoftTokenIn, db: Session = Depends(get_db)):
    """After Sign in with Microsoft: return the current registration to prefill the form."""
    employee = find_employee(db, "", microsoft_email(payload.ms_token))
    if not employee: raise HTTPException(400, "Your Microsoft account does not match an active employee record.")
    existing = registration_of(db, employee.id)
    if existing is None: return {"registered": False}
    return {"registered": True, "gift_preference": existing.gift_preference, "notes": existing.notes or ""}

@app.post("/api/lookup/request-code")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def request_code(request: Request, payload: OtpRequest, db: Session = Depends(get_db)):
    employee = find_employee(db, payload.employee_code, payload.email)
    if not employee: raise HTTPException(400, "Employee details could not be verified.")
    if not is_allocated(db): raise HTTPException(409, "Assignments are not available yet.")
    if not db.scalar(select(Assignment).where(Assignment.giver_id == employee.id)): raise HTTPException(404, "You are not part of this year's Secret Santa draw. Please contact HR.")
    await issue_code(db, employee, "lookup", f"Your Secret Santa verification code | {settings.event_name}", "Use the code below to reveal your Secret Santa recipient.")
    return {"message": "A verification code has been sent to your registered company email."}

@app.post("/api/lookup/verify")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def verify_code(request: Request, payload: OtpVerify, db: Session = Depends(get_db)):
    employee = find_employee(db, payload.employee_code, payload.email)
    if not employee: raise HTTPException(400, "Employee details could not be verified.")
    consume_code(db, employee, "lookup", payload.code); db.commit()
    return reveal_for(db, employee)

@app.post("/api/lookup/microsoft")
@_rate_limit(settings.rate_limit_otp)
@_serialize_database
async def reveal_with_microsoft(request: Request, payload: MicrosoftTokenIn, db: Session = Depends(get_db)):
    employee = find_employee(db, "", microsoft_email(payload.ms_token))
    if not employee: raise HTTPException(400, "Your Microsoft account does not match an active employee record.")
    if not is_allocated(db): raise HTTPException(409, "Assignments are not available yet.")
    return reveal_for(db, employee)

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
    registered_ids = set(db.scalars(select(Registration.employee_id)).all())
    return [{**employee_json(x), "registered": x.id in registered_ids} for x in rows]

@app.post("/api/admin/employees")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def add_employee(request: Request, payload: EmployeeIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    code = payload.employee_code.strip().upper(); email = str(payload.email).lower()
    if db.scalar(select(Employee).where((Employee.employee_code == code) | (Employee.email == email))): raise HTTPException(409, "Employee ID or email already exists.")
    emp = Employee(employee_code=code, name=payload.name.strip(), email=email, department=payload.department, home_address=payload.home_address.strip(), active=payload.active)
    db.add(emp); db.commit(); db.refresh(emp)
    return employee_json(emp)

def in_allocation(db, employee_id):
    return db.scalar(select(Assignment.id).where(or_(Assignment.giver_id == employee_id, Assignment.recipient_id == employee_id))) is not None

@app.put("/api/admin/employees/{employee_id}")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def update_employee(request: Request, employee_id: int, payload: EmployeeIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    emp = db.get(Employee, employee_id)
    if not emp: raise HTTPException(404, "Employee not found.")
    code = payload.employee_code.strip().upper(); email = str(payload.email).lower()
    if db.scalar(select(Employee).where(Employee.id != employee_id, (Employee.employee_code == code) | (Employee.email == email))): raise HTTPException(409, "Another employee already uses this Employee ID or email.")
    if emp.active and not payload.active and in_allocation(db, employee_id): raise HTTPException(409, "This employee is part of the current allocation. Reset the allocation before deactivating them.")
    emp.employee_code = code; emp.name = payload.name.strip(); emp.email = email
    emp.department = payload.department.strip(); emp.home_address = payload.home_address.strip(); emp.active = payload.active
    db.commit(); db.refresh(emp)
    return employee_json(emp)

@app.delete("/api/admin/employees/{employee_id}")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def delete_employee(request: Request, employee_id: int, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    emp = db.get(Employee, employee_id)
    if not emp: raise HTTPException(404, "Employee not found.")
    if in_allocation(db, employee_id): raise HTTPException(409, "This employee is part of the current allocation. Reset the allocation before deleting them.")
    db.execute(delete(Registration).where(Registration.employee_id == employee_id))
    db.execute(delete(LookupCode).where(LookupCode.employee_id == employee_id))
    db.delete(emp); db.commit()
    return {"deleted": employee_id}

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
    row = set_deadline(db, parse_future_deadline(payload.registration_deadline)); db.commit()
    return {"registration_deadline": row.value}

@app.post("/api/admin/allocate")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def allocate_now(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    if is_allocated(db): raise HTTPException(409, "Allocation has already been completed. Reset it first to run a new draw.")
    try: return await allocate(db)
    except ValueError as exc: raise HTTPException(400, str(exc))

@app.post("/api/admin/allocation/reset")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def reset_allocation(request: Request, payload: ResetIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    new_deadline = parse_future_deadline(payload.registration_deadline) if payload.registration_deadline else None
    if new_deadline is None and get_deadline(db) <= datetime.now(timezone.utc):
        # Otherwise the scheduled deadline job would immediately run a new draw.
        raise HTTPException(400, "The registration deadline has already passed. Choose a new future deadline to reset the allocation.")
    assignments = db.execute(delete(Assignment)).rowcount or 0
    db.execute(delete(LookupCode))
    registrations = 0
    if payload.clear_registrations:
        registrations = db.execute(delete(Registration)).rowcount or 0
    if new_deadline: set_deadline(db, new_deadline)
    db.commit()
    return {"assignments_removed": assignments, "registrations_removed": registrations, "registration_deadline": get_deadline(db).isoformat()}

@app.get("/api/admin/registrations")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def list_registrations(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(Registration).order_by(Registration.created_at.desc())).all()
    result = []
    for r in rows:
        e = db.get(Employee, r.employee_id)
        result.append({"id": r.id, "employee_id": e.id, "employee_code": e.employee_code, "name": e.name, "email": e.email, "department": e.department, "gift_preference": r.gift_preference, "notes": r.notes or "", "registered_at": r.created_at.isoformat()})
    return result

@app.put("/api/admin/registrations/{registration_id}")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def update_registration(request: Request, registration_id: int, payload: RegistrationUpdateIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    reg = db.get(Registration, registration_id)
    if not reg: raise HTTPException(404, "Registration not found.")
    reg.gift_preference = payload.gift_preference.strip() or "Surprise me"; reg.notes = payload.notes.strip()
    db.commit()
    return {"id": reg.id, "gift_preference": reg.gift_preference, "notes": reg.notes}

@app.delete("/api/admin/registrations/{registration_id}")
@_rate_limit(settings.rate_limit_admin)
@_serialize_database
async def delete_registration(request: Request, registration_id: int, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    reg = db.get(Registration, registration_id)
    if not reg: raise HTTPException(404, "Registration not found.")
    if in_allocation(db, reg.employee_id): raise HTTPException(409, "This participant is part of the current allocation. Reset the allocation before removing their registration.")
    db.delete(reg); db.commit()
    return {"deleted": registration_id}
