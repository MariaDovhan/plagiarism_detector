"""Verification email delivery via SMTP (Mailpit in local dev) with safe log fallback."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from server.config import get_settings

logger = logging.getLogger(__name__)


def _send_smtp_sync(recipient_email: str, verification_token: str) -> bool:
    """Send verification email synchronously over SMTP."""
    settings = get_settings()
    base = settings.public_base_url.rstrip("/")
    verify_url = f"{base}/api/v1/auth/verify-email?token={verification_token}"

    if not settings.smtp_enabled:
        logger.info(
            "SMTP disabled; verification link for %s: %s (token=%s)",
            recipient_email,
            verify_url,
            verification_token,
        )
        return False

    msg = EmailMessage()
    msg["Subject"] = "Підтвердження реєстрації — Детектор плагіату"
    msg["From"] = settings.smtp_from_email
    msg["To"] = recipient_email
    msg.set_content(
        "Вітаємо!\n\n"
        "Дякуємо за реєстрацію в системі виявлення текстових збігів.\n"
        "Щоб підтвердити електронну адресу та активувати запуск перевірок, "
        "перейдіть за посиланням:\n\n"
        f"{verify_url}\n\n"
        "Або скопіюйте та вставте токен підтвердження безпосередньо в програмі:\n"
        f"{verification_token}\n"
    )

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=5) as server:
            if settings.smtp_use_tls:
                server.starttls()
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        logger.info(
            "Verification email sent to %s via %s:%s",
            recipient_email,
            settings.smtp_host,
            settings.smtp_port,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to send verification email to %s via SMTP (%s). Token fallback logged.",
            recipient_email,
            exc,
        )
        logger.info("Verification fallback URL for %s: %s", recipient_email, verify_url)
        return False


async def send_verification_email(recipient_email: str, verification_token: str) -> bool:
    """Send verification email off the event loop."""
    return await asyncio.to_thread(_send_smtp_sync, recipient_email, verification_token)
