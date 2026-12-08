import secrets, smtplib, ssl
from email.message import EmailMessage
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from .config import settings

basic = HTTPBasic(auto_error=False)

def require_admin(credentials: HTTPBasicCredentials | None = Depends(basic)):
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="HR administrator access required",
        )
    import hmac
    valid_user = hmac.compare_digest(credentials.username.lower(), settings.admin_email.lower())
    valid_pass = hmac.compare_digest(credentials.password, settings.admin_password)
    if not (valid_user and valid_pass):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="HR administrator access required",
        )
    return credentials.username

def send_email(to: str, subject: str, body: str):
    if not settings.smtp_host:
        print(f"\n[EMAIL DEV MODE] To: {to}\nSubject: {subject}\n{body}\n")
        return
    msg = EmailMessage(); msg["Subject"] = subject; msg["From"] = settings.smtp_from; msg["To"] = to; msg.set_content(body)
    client = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
    with client(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        if settings.smtp_starttls and not settings.smtp_use_ssl:
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_username: server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(msg)

def new_otp(): return f"{secrets.randbelow(900000) + 100000}"
