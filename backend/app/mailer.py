"""Outbound email over HTTPS APIs.

Cloudflare Python Workers cannot run SMTP with STARTTLS, and Microsoft 365 is
retiring Basic-auth SMTP submission, so production mail is sent over HTTPS:

* ``graph``  - Microsoft Graph ``sendMail`` with an Entra ID app registration
               (client-credentials flow, ``Mail.Send`` application permission).
* ``resend`` - Resend REST API (https://resend.com) with an API key.
* ``smtp``   - classic SMTP; only for local / Docker deployments.

``EMAIL_PROVIDER`` selects one explicitly; when blank the first configured
provider in the order above is used. With nothing configured, local runs print
the message to the console and Worker runs raise ``EmailError``.
"""
import asyncio
import json
import smtplib
import ssl
from email.message import EmailMessage
from time import monotonic
from urllib import error as urlerror, parse, request as urlrequest

from .config import settings

import sys

# Cloudflare Python Workers run on Pyodide (WebAssembly). The pyodide package can
# also be installed locally as a dev dependency, so detect the platform instead.
IN_WORKER = sys.platform == "emscripten"
if IN_WORKER:
    from pyodide.http import pyfetch  # type: ignore
else:  # pragma: no cover - local / Docker runtime
    pyfetch = None


class EmailError(RuntimeError):
    """Raised when a message could not be handed to the email provider."""


_graph_token = {"value": "", "expires": 0.0}


async def _http(method: str, url: str, headers: dict, body: str) -> tuple[int, str]:
    # Some APIs (e.g. Resend behind Cloudflare) reject urllib's default User-Agent.
    headers = {"User-Agent": "tech9labs-secret-santa/1.0", **headers}
    if IN_WORKER:
        response = await pyfetch(url, method=method, headers=headers, body=body)
        return response.status, await response.text()

    def call():
        req = urlrequest.Request(url, data=body.encode(), headers=headers, method=method)
        try:
            with urlrequest.urlopen(req, timeout=20) as res:
                return res.status, res.read().decode(errors="replace")
        except urlerror.HTTPError as exc:
            return exc.code, exc.read().decode(errors="replace")

    return await asyncio.to_thread(call)


def provider() -> str:
    chosen = settings.email_provider.strip().lower()
    if chosen:
        return chosen
    if settings.ms_tenant_id and settings.ms_client_id and settings.ms_client_secret:
        return "graph"
    if settings.resend_api_key:
        return "resend"
    if settings.smtp_host:
        return "smtp"
    return ""


async def _graph_access_token() -> str:
    if _graph_token["value"] and _graph_token["expires"] > monotonic() + 60:
        return _graph_token["value"]
    status, text = await _http(
        "POST",
        f"https://login.microsoftonline.com/{parse.quote(settings.ms_tenant_id)}/oauth2/v2.0/token",
        {"Content-Type": "application/x-www-form-urlencoded"},
        parse.urlencode({
            "client_id": settings.ms_client_id,
            "client_secret": settings.ms_client_secret,
            "scope": "https://graph.microsoft.com/.default",
            "grant_type": "client_credentials",
        }),
    )
    if status != 200:
        raise EmailError(f"Microsoft identity token request failed (HTTP {status}): {text[:300]}")
    data = json.loads(text)
    _graph_token["value"] = data["access_token"]
    _graph_token["expires"] = monotonic() + int(data.get("expires_in", 3600))
    return _graph_token["value"]


async def _send_graph(to: str, subject: str, body: str, html: str = ""):
    token = await _graph_access_token()
    status, text = await _http(
        "POST",
        f"https://graph.microsoft.com/v1.0/users/{parse.quote(settings.smtp_from)}/sendMail",
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json.dumps({
            "message": {
                "subject": subject,
                "body": {"contentType": "HTML", "content": html} if html else {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": to}}],
            },
            "saveToSentItems": False,
        }),
    )
    if status not in (200, 202):
        raise EmailError(f"Microsoft Graph sendMail failed (HTTP {status}): {text[:300]}")


async def _send_resend(to: str, subject: str, body: str, html: str = ""):
    payload = {"from": settings.smtp_from, "to": [to], "subject": subject, "text": body}
    if html:
        payload["html"] = html
    status, text = await _http(
        "POST",
        "https://api.resend.com/emails",
        {"Authorization": f"Bearer {settings.resend_api_key}", "Content-Type": "application/json"},
        json.dumps(payload),
    )
    if status not in (200, 201, 202):
        raise EmailError(f"Resend API failed (HTTP {status}): {text[:300]}")


def _send_smtp_blocking(to: str, subject: str, body: str, html: str = ""):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    client = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
    with client(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        if settings.smtp_starttls and not settings.smtp_use_ssl:
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(msg)


async def send_email(to: str, subject: str, body: str, html: str = ""):
    """Send an email with a plain-text body and optional HTML version. Raises ``EmailError`` on failure."""
    name = provider()
    try:
        if name == "graph":
            await _send_graph(to, subject, body, html)
        elif name == "resend":
            await _send_resend(to, subject, body, html)
        elif name == "smtp":
            if IN_WORKER:
                raise EmailError("SMTP is not supported on Cloudflare Workers; configure Microsoft Graph or Resend.")
            await asyncio.to_thread(_send_smtp_blocking, to, subject, body, html)
        elif not name:
            if IN_WORKER:
                raise EmailError("No email provider is configured (set MS_TENANT_ID/MS_CLIENT_ID/MS_CLIENT_SECRET or RESEND_API_KEY).")
            print(f"\n[EMAIL DEV MODE] To: {to}\nSubject: {subject}\n{body}\n")
        else:
            raise EmailError(f"Unknown EMAIL_PROVIDER '{name}'.")
    except EmailError:
        raise
    except Exception as exc:
        raise EmailError(f"{name or 'email'} delivery failed: {exc}") from exc
