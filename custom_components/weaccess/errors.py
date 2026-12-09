"""Translated errors shown to the user (texts in strings.json "exceptions")."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .api import WeAccessError
from .const import DOMAIN


def api_error(action: str, err: WeAccessError, **placeholders: str) -> HomeAssistantError:
    """<action>_not_sent when the lock was busy (nothing sent), <action>_busy when
    WeAccess or the lock did not answer (outcome unknown), else <action>_failed."""
    if err.key:
        key = err.key
    else:
        kind = "not_sent" if err.not_sent and action in ("unlock", "lock") else "busy" if err.transient else "failed"
        key = f"{action}_{kind}"
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"error": str(err), **placeholders},
    )


def invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders or None
    )
