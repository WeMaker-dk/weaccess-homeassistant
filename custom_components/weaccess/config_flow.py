"""Config flow for WeAccess (prototype: partner key; phase 1 = OAuth2)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import WeAccessApi, WeAccessAuthError, WeAccessError
from .const import (
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_PARTNER_KEY,
    CONF_SITE_ID,
    DEFAULT_BASE_URL,
    DOMAIN,
)

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SITE_ID): str,
        vol.Required(CONF_PARTNER_KEY): str,
        vol.Required(CONF_API_KEY): str,
        vol.Optional(CONF_BASE_URL, default=DEFAULT_BASE_URL): str,
    }
)


class WeAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            site_id = user_input[CONF_SITE_ID].strip()
            await self.async_set_unique_id(site_id)
            self._abort_if_unique_id_configured()
            api = WeAccessApi(
                async_get_clientsession(self.hass),
                user_input[CONF_BASE_URL],
                user_input[CONF_PARTNER_KEY].strip(),
                user_input[CONF_API_KEY].strip(),
                site_id,
            )
            try:
                title = await api.site_name()
            except WeAccessAuthError:
                errors["base"] = "invalid_auth"
            except WeAccessError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title=f"WeAccess {title}", data=user_input)
        return self.async_show_form(step_id="user", data_schema=SCHEMA, errors=errors)
