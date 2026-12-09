"""Festive HTML email templates.

Layout uses tables and inline styles so it renders in Outlook, Gmail and
mobile clients. The CSS animations (falling snow, twinkling lights, wobbling
gift, shimmering name) are a progressive enhancement: Apple Mail, iOS Mail,
Outlook.com / new Outlook and Thunderbird play them; clients that strip
<style> (e.g. Outlook desktop on Windows, Gmail) show the same design static.
"""
from html import escape

from .config import settings

_STYLE = """
<style>
  @keyframes ss-fall { 0% { transform: translateY(-30px); opacity: 0; } 10% { opacity: 1; } 100% { transform: translateY(260px); opacity: 0; } }
  @keyframes ss-twinkle { 0%, 100% { opacity: .35; } 50% { opacity: 1; } }
  @keyframes ss-wobble { 0%, 100% { transform: rotate(0deg) scale(1); } 20% { transform: rotate(-8deg) scale(1.06); } 40% { transform: rotate(7deg) scale(1.06); } 60% { transform: rotate(-4deg); } 80% { transform: rotate(3deg); } }
  @keyframes ss-shimmer { 0% { background-position: -200% 0; } 100% { background-position: 200% 0; } }
  @keyframes ss-pop { 0% { transform: scale(.6); opacity: 0; } 70% { transform: scale(1.08); opacity: 1; } 100% { transform: scale(1); } }
  .ss-snow { position: absolute; top: 0; color: #ffffff; font-size: 16px; animation: ss-fall 7s linear infinite; }
  .ss-light { display: inline-block; animation: ss-twinkle 1.4s ease-in-out infinite; }
  .ss-gift { display: inline-block; animation: ss-wobble 2.6s ease-in-out infinite; transform-origin: 50% 80%; }
  .ss-name { background: linear-gradient(90deg, #b8172b 0%, #e7c98e 25%, #b8172b 50%, #e7c98e 75%, #b8172b 100%); background-size: 200% 100%; -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; animation: ss-shimmer 4s linear infinite; }
  .ss-pop { display: inline-block; animation: ss-pop .9s ease-out both; }
  @media (max-width: 620px) { .ss-card { width: 100% !important; } .ss-pad { padding: 24px 20px !important; } }
  @media (prefers-reduced-motion: reduce) { .ss-snow, .ss-light, .ss-gift, .ss-name, .ss-pop { animation: none !important; } .ss-snow { display: none; } }
</style>
"""

_LIGHT_COLORS = ["#e0394a", "#e7c98e", "#3fb37f", "#5aa9e6", "#e0394a", "#e7c98e", "#3fb37f", "#5aa9e6", "#e0394a", "#e7c98e", "#3fb37f", "#5aa9e6"]


def _lights():
    return "".join(
        f'<span class="ss-light" style="color:{color};font-size:18px;letter-spacing:6px;animation-delay:{(i % 4) * 0.35:.2f}s">&#9679;</span>'
        for i, color in enumerate(_LIGHT_COLORS)
    )


def _snow():
    flakes = [(6, 0), (18, 2.1), (31, 4.4), (44, 1.2), (57, 3.3), (70, 0.6), (83, 5.1), (94, 2.7)]
    return "".join(
        f'<span class="ss-snow" style="left:{left}%;animation-delay:{delay}s">&#10052;</span>' for left, delay in flakes
    )


def _layout(preheader: str, title: str, inner_html: str) -> str:
    logo = f"{settings.frontend_origin.rstrip('/')}/tech9labs-logo.png"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only"><title>{escape(title)}</title>{_STYLE}</head>
<body style="margin:0;padding:0;background:#0f3d2e;font-family:'Segoe UI',Helvetica,Arial,sans-serif;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{escape(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#0f3d2e;">
<tr><td align="center" style="padding:28px 12px;">
  <table role="presentation" class="ss-card" width="600" cellpadding="0" cellspacing="0" border="0" style="width:600px;max-width:600px;background:#ffffff;border-radius:22px;overflow:hidden;">
    <tr><td style="height:8px;line-height:8px;font-size:0;background:repeating-linear-gradient(45deg,#c62832 0 14px,#ffffff 14px 28px);background-color:#c62832;">&nbsp;</td></tr>
    <tr><td align="center" style="position:relative;overflow:hidden;background:#14523c;background-image:radial-gradient(circle at 20% 0%,#1f6b4f 0%,#14523c 55%,#0f3d2e 100%);padding:30px 24px 26px;color:#ffffff;">
      <div style="position:relative;">{_snow()}
        <img src="{escape(logo)}" alt="Tech9labs" width="170" style="display:block;margin:0 auto 18px;background:#ffffff;border-radius:10px;padding:6px 10px;border:0;">
        <div style="margin-bottom:14px;">{_lights()}</div>
        <div class="ss-gift" style="font-size:58px;line-height:1;">&#127873;</div>
        <div style="margin-top:14px;font-size:12px;font-weight:700;letter-spacing:3px;color:#e7c98e;">{escape(settings.event_name.upper())}</div>
        <div style="margin-top:8px;font-family:Georgia,'Times New Roman',serif;font-style:italic;font-size:28px;line-height:1.25;color:#ffffff;">{escape(title)}</div>
      </div>
    </td></tr>
    <tr><td class="ss-pad" style="padding:32px 40px;color:#334155;font-size:15px;line-height:1.65;">{inner_html}</td></tr>
    <tr><td align="center" style="background:#faf7ef;border-top:1px solid #e8dfca;padding:18px 24px;font-size:12px;color:#64748b;">
      &#127876; Merry Christmas from the Tech9labs People &amp; Culture team<br>
      <span style="color:#94a3b8;">Private &middot; Fair &middot; Festive</span>
    </td></tr>
    <tr><td style="height:8px;line-height:8px;font-size:0;background:repeating-linear-gradient(45deg,#c62832 0 14px,#ffffff 14px 28px);background-color:#c62832;">&nbsp;</td></tr>
  </table>
</td></tr></table></body></html>"""


def _greeting(name: str) -> str:
    return f'<p style="margin:0 0 16px;font-size:17px;color:#0f3d2e;">Ho ho ho, <b>{escape(name)}</b>! &#127877;</p>'


def assignment_email(giver_name: str, recipient_name: str, recipient_address: str = "", gift_preference: str = "", notes: str = "") -> tuple[str, str]:
    """Return (plain_text, html) for the Secret Santa assignment email."""
    budget = f"₹{settings.gift_budget}"
    hint_rows = ""
    if gift_preference:
        hint_rows += f'<tr><td style="padding:6px 0;color:#64748b;width:130px;vertical-align:top;">Gift preference</td><td style="padding:6px 0;color:#0f3d2e;font-weight:600;">{escape(gift_preference)}</td></tr>'
    if notes:
        hint_rows += f'<tr><td style="padding:6px 0;color:#64748b;vertical-align:top;">Their hints</td><td style="padding:6px 0;color:#0f3d2e;">{escape(notes)}</td></tr>'
    hint_rows += f'<tr><td style="padding:6px 0;color:#64748b;">Gift budget</td><td style="padding:6px 0;color:#0f3d2e;font-weight:600;">{budget} per person</td></tr>'

    address = (recipient_address or "").strip()
    address_html = (
        escape(address).replace("\n", "<br>") if address
        else '<span style="color:#b8172b;">Address not on file. Please contact HR for the delivery address.</span>'
    )
    address_block = f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:22px;border:1px solid #cfe3d8;border-left:5px solid #c62832;border-radius:14px;background:#ffffff;">
  <tr><td style="padding:18px 20px;">
    <div style="font-size:11px;font-weight:700;letter-spacing:2px;color:#14523c;">&#128205; HOME DELIVERY ADDRESS</div>
    <div style="margin-top:8px;font-size:16px;line-height:1.5;font-weight:600;color:#0f3d2e;">{address_html}</div>
    <div style="margin-top:10px;font-size:13px;line-height:1.55;color:#64748b;">&#128666; Can't hand it over at the office? If {escape(recipient_name)} lives or works far away, order online or courier the gift straight to this address. Keep the sender name anonymous to protect the surprise!</div>
  </td></tr>
</table>"""

    inner = f"""{_greeting(giver_name)}
<p style="margin:0 0 22px;">The elves have shuffled the names and the sleigh is loaded. This year, you are the Secret Santa for&hellip;</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border:2px dashed #e7c98e;border-radius:18px;background:#fffaf0;">
  <tr><td align="center" style="padding:26px 18px;">
    <div style="font-size:11px;font-weight:700;letter-spacing:3px;color:#14523c;">&#10024; YOUR GIFTEE &#10024;</div>
    <div class="ss-pop" style="margin-top:10px;"><span class="ss-name" style="font-family:Georgia,'Times New Roman',serif;font-size:34px;font-weight:700;color:#b8172b;">{escape(recipient_name)}</span></div>
  </td></tr>
</table>
{address_block}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:22px;font-size:14px;">{hint_rows}</table>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:24px;background:#f0f7f3;border-radius:14px;">
  <tr><td style="padding:16px 20px;font-size:14px;color:#14523c;">
    <b>&#129323; Shh&hellip; keep it a secret!</b><br>
    Pick something thoughtful, wrap it with love and let the surprise do the rest.
  </td></tr>
</table>
<p style="margin:26px 0 0;">Warm wishes,<br><b style="color:#0f3d2e;">Tech9labs HR Team</b></p>"""

    text = (
        f"Hello {giver_name},\n\n"
        f"You are the Secret Santa for: {recipient_name}\n\n"
        + f"Home delivery address: {address or 'Not on file. Please contact HR.'}\n"
        + "If they are far from the office, order online or courier the gift to this address (keep the sender anonymous).\n\n"
        + (f"Gift preference: {gift_preference}\n" if gift_preference else "")
        + (f"Their hints: {notes}\n" if notes else "")
        + f"Gift budget: {budget} per person\n\n"
        "Keep it a secret and enjoy the celebration!\n\nTech9labs HR Team"
    )
    return text, _layout(f"Your Secret Santa giftee is waiting inside! {budget} budget.", "Your Secret Santa match is here!", inner)


def code_email(name: str, intro: str, code: str) -> tuple[str, str]:
    """Return (plain_text, html) for a one-time verification code email."""
    digits = "".join(
        f'<span style="display:inline-block;min-width:34px;margin:0 3px;padding:10px 0;border-radius:10px;background:#14523c;color:#ffffff;font-family:Consolas,Menlo,monospace;font-size:26px;font-weight:700;text-align:center;">{escape(d)}</span>'
        for d in code
    )
    inner = f"""{_greeting(name)}
<p style="margin:0 0 22px;">{escape(intro)}</p>
<div align="center" style="text-align:center;margin:0 0 8px;" aria-label="Verification code {escape(code)}">{digits}</div>
<p style="margin:14px 0 0;text-align:center;font-size:13px;color:#64748b;">This code expires in 10 minutes. Never share it with anyone, not even an elf.</p>
<p style="margin:26px 0 0;">Warm wishes,<br><b style="color:#0f3d2e;">Tech9labs HR Team</b></p>"""
    text = f"Hello {name},\n\n{intro}\n\nYour one-time verification code is {code}. It expires in 10 minutes. Do not share it.\n\nTech9labs HR Team"
    return text, _layout(f"Your verification code is {code}", "Your magic code", inner)
