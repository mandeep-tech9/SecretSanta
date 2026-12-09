"""Sign in with Microsoft (Entra ID, OpenID Connect authorization-code flow).

The backend exchanges the authorization code with the client secret directly
at Microsoft's token endpoint over TLS, so per OpenID Connect Core 3.1.3.7 the
ID token's signature check may be replaced by TLS server validation. Claims
(audience, issuer, tenant, expiry, nonce) are still checked.

After sign-in the backend issues a short-lived HMAC-signed token containing the
verified email; the frontend sends it instead of an email OTP code.
"""
import base64
import hashlib
import hmac
import json
import time
from urllib import parse

from .config import settings
from .mailer import _http

SCOPES = "openid email profile"
_DEFAULT_SECRET = "replace-with-a-long-random-secret"


def enabled() -> bool:
    return bool(
        settings.ms_tenant_id and settings.ms_client_id and settings.ms_client_secret
        and settings.secret_key and settings.secret_key != _DEFAULT_SECRET
    )


def redirect_uri() -> str:
    return settings.frontend_origin.rstrip("/") + "/api/auth/microsoft/callback"


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(raw: str) -> str:
    return _b64e(hmac.new(settings.secret_key.encode(), raw.encode(), hashlib.sha256).digest())


def sign(payload: dict, ttl_seconds: int) -> str:
    raw = _b64e(json.dumps({**payload, "exp": int(time.time()) + ttl_seconds}, separators=(",", ":")).encode())
    return f"{raw}.{_signature(raw)}"


def verify(token: str, kind: str) -> dict | None:
    try:
        raw, sig = token.split(".")
        if not hmac.compare_digest(sig, _signature(raw)):
            return None
        body = json.loads(_b64d(raw))
    except Exception:
        return None
    if body.get("kind") != kind or body.get("exp", 0) < time.time():
        return None
    return body


def authorize_url(state: str, nonce: str) -> str:
    query = parse.urlencode({
        "client_id": settings.ms_client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri(),
        "response_mode": "query",
        "scope": SCOPES,
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    })
    return f"https://login.microsoftonline.com/{parse.quote(settings.ms_tenant_id)}/oauth2/v2.0/authorize?{query}"


async def exchange_code(code: str, nonce: str) -> str:
    """Redeem the code and return the signed-in user's lower-cased email."""
    status, text = await _http(
        "POST",
        f"https://login.microsoftonline.com/{parse.quote(settings.ms_tenant_id)}/oauth2/v2.0/token",
        {"Content-Type": "application/x-www-form-urlencoded"},
        parse.urlencode({
            "client_id": settings.ms_client_id,
            "client_secret": settings.ms_client_secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(),
            "scope": SCOPES,
        }),
    )
    if status != 200:
        raise ValueError(f"Token request failed (HTTP {status}): {text[:300]}")
    id_token = json.loads(text).get("id_token", "")
    claims = json.loads(_b64d(id_token.split(".")[1]))
    tid = claims.get("tid", "")
    if claims.get("aud") != settings.ms_client_id:
        raise ValueError("ID token audience mismatch")
    if claims.get("iss") != f"https://login.microsoftonline.com/{tid}/v2.0":
        raise ValueError("ID token issuer mismatch")
    # MS_TENANT_ID may be the tenant GUID or a domain; when it is a GUID it must match.
    if "-" in settings.ms_tenant_id and tid.lower() != settings.ms_tenant_id.lower():
        raise ValueError("Account is from a different Microsoft tenant")
    if claims.get("exp", 0) < time.time() or claims.get("nonce") != nonce:
        raise ValueError("ID token expired or nonce mismatch")
    email = (claims.get("email") or claims.get("preferred_username") or claims.get("upn") or "").strip().lower()
    if "@" not in email:
        raise ValueError("No email address in Microsoft account")
    return email
