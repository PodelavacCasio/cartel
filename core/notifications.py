"""SMS notifications sent through the Vonage SMS API.

Credentials live in ``settings.VONAGE_API_KEY`` / ``VONAGE_API_SECRET`` (read
from the environment — see ``viceinter/settings.py``). If they are not
configured, notifications are skipped with a log warning rather than raising,
so task creation never fails because SMS delivery isn't set up.
"""
import logging
import re

from django.conf import settings

logger = logging.getLogger("core.notifications")

_client = None


def _get_client():
    """Lazily build the Vonage client so importing this module never requires
    the ``vonage`` package to be configured (or installed, for tests)."""
    global _client
    if _client is None:
        if not (settings.VONAGE_API_KEY and settings.VONAGE_API_SECRET):
            return None
        import vonage

        _client = vonage.Vonage(
            vonage.Auth(
                api_key=settings.VONAGE_API_KEY,
                api_secret=settings.VONAGE_API_SECRET,
            )
        )
    return _client


def _normalize_phone(raw):
    """Strip everything but digits — Vonage expects E.164 without a leading +."""
    digits = re.sub(r"\D", "", raw or "")
    return digits


def notify_task_assigned(task):
    """Text the assignee that a new task was created for them."""
    assignee = task.assignee
    if assignee is None:
        return

    profile = getattr(assignee, "profile", None)
    phone = _normalize_phone(getattr(profile, "phone", ""))
    if not phone:
        return

    client = _get_client()
    if client is None:
        logger.warning(
            "VONAGE_API_KEY/VONAGE_API_SECRET nejsou nastaveny — SMS o úkolu "
            "„%s“ nebyla odeslána.",
            task.title,
        )
        return

    from vonage_sms import SmsMessage

    message = SmsMessage(
        to=phone,
        from_=settings.VONAGE_SMS_FROM,
        text=f"Nový úkol „{task.title}“ ({task.project.name}) vám byl přiřazen ve ViceInter.",
    )
    try:
        client.sms.send(message)
    except Exception:
        logger.exception("Odeslání SMS o úkolu „%s“ selhalo.", task.title)
