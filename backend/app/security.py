import secrets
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

def new_otp(): return f"{secrets.randbelow(900000) + 100000}"
