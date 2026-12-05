"""
Transactional email delivery (password resets, institutional verification codes).

Providers:
- resend: HTTPS API (https://resend.com) — recommended for hosted deployments.
- smtp:   any SMTP relay (Gmail app password, Mailgun, SES SMTP, Brevo, ...).
- log:    development/test only; writes a redacted notice to the server log.

Delivery never raises into request handlers: a failed send is logged and the API
still responds generically, so attackers cannot probe which addresses exist.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Callable, List, Optional, Tuple

import httpx

from app.config import settings

logger = logging.getLogger("campusconnect.email")

# Test hook: captures (to, subject, text) instead of sending.
_TEST_OUTBOX: Optional[List[Tuple[str, str, str]]] = None
_DELIVERY_OVERRIDE: Optional[Callable[[str, str, str], None]] = None


def capture_outbox(outbox: Optional[List[Tuple[str, str, str]]]) -> None:
    """Route all outgoing mail into `outbox` (tests). Pass None to restore normal delivery."""
    global _TEST_OUTBOX
    _TEST_OUTBOX = outbox


def set_delivery_override(fn: Optional[Callable[[str, str, str], None]]) -> None:
    global _DELIVERY_OVERRIDE
    _DELIVERY_OVERRIDE = fn


def _html_wrap(title: str, body_html: str) -> str:
    return f"""<!doctype html><html><body style="margin:0;background:#F8FAFC;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#0F172A">
<table width="100%" cellpadding="0" cellspacing="0" style="padding:32px 12px"><tr><td align="center">
<table width="100%" style="max-width:520px;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:16px;padding:28px">
<tr><td style="font-size:20px;font-weight:800;color:#4F46E5;padding-bottom:12px">CampusConnect</td></tr>
<tr><td style="font-size:17px;font-weight:700;padding-bottom:8px">{title}</td></tr>
<tr><td style="font-size:14px;line-height:1.6;color:#334155">{body_html}</td></tr>
<tr><td style="font-size:12px;color:#94A3B8;padding-top:20px">If you did not request this, you can safely ignore this email.</td></tr>
</table></td></tr></table></body></html>"""


def send_email(to: str, subject: str, text: str, html: Optional[str] = None) -> bool:
    """Send an email via the configured provider. Returns True on accepted delivery."""
    if _TEST_OUTBOX is not None:
        _TEST_OUTBOX.append((to, subject, text))
        return True
    if _DELIVERY_OVERRIDE is not None:
        _DELIVERY_OVERRIDE(to, subject, text)
        return True

    provider = settings.EMAIL_PROVIDER
    try:
        if provider == "resend":
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
                json={"from": settings.EMAIL_FROM, "to": [to], "subject": subject, "text": text, "html": html or text},
                timeout=10.0,
            )
            if resp.status_code >= 300:
                logger.error("Resend rejected email to %s: %s %s", _mask(to), resp.status_code, resp.text[:300])
                return False
            return True

        if provider == "smtp":
            msg = EmailMessage()
            msg["From"] = settings.EMAIL_FROM
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(text)
            if html:
                msg.add_alternative(html, subtype="html")
            if settings.SMTP_PORT == 465:
                with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, context=ssl.create_default_context(), timeout=15) as s:
                    if settings.SMTP_USERNAME:
                        s.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                    s.send_message(msg)
            else:
                with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as s:
                    if settings.SMTP_USE_TLS:
                        s.starttls(context=ssl.create_default_context())
                    if settings.SMTP_USERNAME:
                        s.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                    s.send_message(msg)
            return True

        # provider == "log": development only — never log secrets in hosted environments
        if settings.IS_DEV_OR_TEST:
            logger.info("[DEV EMAIL] to=%s subject=%s\n%s", to, subject, text)
        else:
            logger.warning("EMAIL_PROVIDER=log: dropped email to %s (subject=%s)", _mask(to), subject)
        return True
    except Exception as exc:  # pragma: no cover - network failure paths
        logger.error("Email delivery to %s failed: %s", _mask(to), exc)
        return False


def _mask(addr: str) -> str:
    local, _, domain = addr.partition("@")
    return f"{local[:2]}***@{domain}" if domain else "***"


def send_password_reset_email(to: str, raw_token: str) -> bool:
    minutes = max(1, settings.PASSWORD_RESET_TTL_SEC // 60)
    text = (
        "We received a request to reset your CampusConnect password.\n\n"
        f"Your reset code is:\n\n{raw_token}\n\n"
        f"Paste it into the app's 'Reset password' screen within {minutes} minutes. The code works once."
    )
    html = _html_wrap(
        "Reset your password",
        "We received a request to reset your password. Paste this code into the app's "
        f"<b>Reset password</b> screen within {minutes} minutes:"
        f'<div style="margin:16px 0;padding:14px;background:#EEF2FF;border-radius:10px;font-family:monospace;'
        f'font-size:13px;word-break:break-all">{raw_token}</div>The code works once.',
    )
    return send_email(to, "Reset your CampusConnect password", text, html)


def send_verification_code_email(to: str, code: str) -> bool:
    minutes = max(1, settings.VERIFICATION_CODE_TTL_SEC // 60)
    text = (
        f"Your CampusConnect student verification code is {code}.\n\n"
        f"Enter it in the app within {minutes} minutes to verify your student status."
    )
    html = _html_wrap(
        "Verify your student email",
        f"Enter this code in the app within {minutes} minutes:"
        f'<div style="margin:16px 0;font-size:32px;font-weight:800;letter-spacing:8px;color:#4F46E5">{code}</div>',
    )
    return send_email(to, f"{code} is your CampusConnect verification code", text, html)
