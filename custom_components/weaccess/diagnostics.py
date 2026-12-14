"""Diagnostics download (Settings > Devices & services > WeAccess > ...).

For support: lock status, settings and errors. Keys, the unlock code hash,
guest names and codes are left out.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import WeAccessConfigEntry
from .const import (
    CONF_ACCOUNT_ID,
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_PARTNER_KEY,
    CONF_SITE_ID,
    OPT_CODE_HASH,
    OPT_CODE_SALT,
)

# "token" holds the app-account sign-in (access + refresh token): with it
# anyone could control the locks. Account id and title (e-mail or site
# name) are personal; the site id says which business it is.
TO_REDACT = {
    CONF_SITE_ID,
    CONF_API_KEY,
    CONF_PARTNER_KEY,
    OPT_CODE_HASH,
    OPT_CODE_SALT,
    CONF_ACCOUNT_ID,
    "token",
    "access_token",
    "refresh_token",
}


def _without_url_login(data: dict[str, Any]) -> dict[str, Any]:
    """Keep only scheme, host and path of the API URL (never a user:password@)."""
    url = data.get(CONF_BASE_URL)
    if isinstance(url, str):
        parts = urlsplit(url)
        data[CONF_BASE_URL] = f"{parts.scheme}://{parts.hostname or ''}{parts.path}"
    return data


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: WeAccessConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    guests = coordinator.guests
    return {
        "entry": {
            "title": "**REDACTED**",
            "data": async_redact_data(_without_url_login(dict(entry.data)), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "last_update_success": coordinator.last_update_success,
        "last_exception": repr(coordinator.last_exception) if coordinator.last_exception else None,
        "doors": {door_id: asdict(door) for door_id, door in (coordinator.data or {}).items()},
        "guests": None
        if guests is None
        else [
            {
                "guest_id": g.visit_id,
                "status": g.status,
                "valid_from": g.valid_from,
                "valid_to": g.valid_to,
                "doors": [{"door_id": d.door_id, "on_lock": d.on_lock} for d in g.doors],
            }
            for g in guests
        ],
        "passage_soon": {
            door_id: {"time_zone": str(tz), "days": [asdict(d) for d in days]}
            for door_id, (tz, days) in coordinator.passage_soon.items()
        },
        "events": coordinator.diagnostics_events(),
    }
