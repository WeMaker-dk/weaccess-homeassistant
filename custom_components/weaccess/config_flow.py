"""Config flow for WeAccess.

Two ways in: a WeAccess app account (OAuth2 + PKCE, the default) or a
business partner key ("Erhverv / partner").
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import config_entry_oauth2_flow, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import WeAccessApi, WeAccessAuthError, WeAccessError
from .oauth import async_ensure_implementation
from .const import (
    AUTH_ACCOUNT,
    AUTH_PARTNER,
    CODE_PATTERN,
    CONF_ACCOUNT_ID,
    CONF_AUTH_MODE,
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_PARTNER_KEY,
    CONF_SITE_ID,
    DEFAULT_BASE_URL,
    DEFAULT_LOW_BATTERY,
    DOMAIN,
    OPT_CODE_HASH,
    OPT_CODE_SALT,
    OPT_LOW_BATTERY,
    OPT_REQUIRE_CODE,
)

# Keys are masked while typed.
SECRET = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SITE_ID): str,
        vol.Required(CONF_PARTNER_KEY): SECRET,
        vol.Required(CONF_API_KEY): SECRET,
        vol.Optional(CONF_BASE_URL, default=DEFAULT_BASE_URL): str,
    }
)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PARTNER_KEY): SECRET, vol.Required(CONF_API_KEY): SECRET})
NEW_CODE = "new_code"


def hash_code(code: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), 100_000).hex()


def code_matches(code: str | None, options: dict[str, Any]) -> bool:
    stored = options.get(OPT_CODE_HASH)
    salt = options.get(OPT_CODE_SALT)
    if not code or not stored or not salt:
        return False
    return hmac.compare_digest(hash_code(code, salt), stored)


class _StaticToken:
    """Just enough of an OAuth2Session to call the API once with a fresh token."""

    def __init__(self, access_token: str) -> None:
        self.token = {"access_token": access_token}

    async def async_ensure_token_valid(self) -> None:
        return None


class WeAccessConfigFlow(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    DOMAIN = DOMAIN
    VERSION = 1

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WeAccessOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["account", "partner"])

    async def async_step_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Sign in with a WeAccess app account at weaccess.net/connect."""
        await async_ensure_implementation(self.hass)
        return await self.async_step_pick_implementation()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        api = WeAccessApi(
            async_get_clientsession(self.hass),
            DEFAULT_BASE_URL,
            oauth=_StaticToken(data["token"]["access_token"]),  # type: ignore[arg-type]
        )
        try:
            account_id, email = await api.account()
        except WeAccessAuthError:
            return self.async_abort(reason="invalid_auth")
        except WeAccessError:
            return self.async_abort(reason="cannot_connect")
        await self.async_set_unique_id(f"account_{account_id}")
        entry_data = {**data, CONF_AUTH_MODE: AUTH_ACCOUNT, CONF_ACCOUNT_ID: account_id}
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=entry_data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f"WeAccess {email}", data=entry_data)

    async def async_step_partner(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {k: str(v).strip() for k, v in user_input.items()}
            site_id = data[CONF_SITE_ID]
            await self.async_set_unique_id(site_id)
            self._abort_if_unique_id_configured()
            api = WeAccessApi(
                async_get_clientsession(self.hass),
                data[CONF_BASE_URL],
                data[CONF_PARTNER_KEY],
                data[CONF_API_KEY],
                site_id,
            )
            try:
                title = await api.site_name()
            except WeAccessAuthError:
                errors["base"] = "invalid_auth"
            except WeAccessError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title=f"WeAccess {title}", data={**data, CONF_AUTH_MODE: AUTH_PARTNER})
        return self.async_show_form(step_id="partner", data_schema=SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The sign-in or the stored keys were rejected; ask again."""
        if entry_data.get(CONF_AUTH_MODE) == AUTH_ACCOUNT:
            return await self.async_step_reauth_account()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_account(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """App account: confirm, then sign in again at weaccess.net/connect."""
        if user_input is None:
            return self.async_show_form(
                step_id="reauth_account",
                description_placeholders={"site": self._get_reauth_entry().title},
            )
        await async_ensure_implementation(self.hass)
        return await self.async_step_pick_implementation()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **{k: str(v).strip() for k, v in user_input.items()}}
            api = WeAccessApi(
                async_get_clientsession(self.hass),
                data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
                data[CONF_PARTNER_KEY],
                data[CONF_API_KEY],
                data[CONF_SITE_ID],
            )
            try:
                await api.site_name()
            except WeAccessAuthError:
                errors["base"] = "invalid_auth"
            except WeAccessError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"site": entry.title},
        )


class WeAccessOptionsFlow(OptionsFlow):
    """Code for unlocking from Home Assistant, and the low-battery limit.

    The code is stored only as a salted hash. Leaving the new code empty
    keeps the current one.
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        current = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            require = bool(user_input.get(OPT_REQUIRE_CODE))
            new_code = str(user_input.get(NEW_CODE) or "").strip()
            options: dict[str, Any] = {
                OPT_REQUIRE_CODE: require,
                OPT_LOW_BATTERY: int(user_input.get(OPT_LOW_BATTERY, DEFAULT_LOW_BATTERY)),
            }
            if new_code and not re.match(CODE_PATTERN, new_code):
                errors[NEW_CODE] = "invalid_code"
            elif new_code:
                salt = secrets.token_hex(16)
                options[OPT_CODE_SALT] = salt
                options[OPT_CODE_HASH] = await self.hass.async_add_executor_job(hash_code, new_code, salt)
            elif require and current.get(OPT_CODE_HASH):
                options[OPT_CODE_SALT] = current.get(OPT_CODE_SALT)
                options[OPT_CODE_HASH] = current.get(OPT_CODE_HASH)
            elif require:
                errors[NEW_CODE] = "code_required"
            if not errors:
                return self.async_create_entry(data=options)
        schema = vol.Schema(
            {
                vol.Required(OPT_REQUIRE_CODE, default=bool(current.get(OPT_REQUIRE_CODE, False))): bool,
                vol.Optional(NEW_CODE): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    OPT_LOW_BATTERY, default=int(current.get(OPT_LOW_BATTERY, DEFAULT_LOW_BATTERY))
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=5, max=60, step=5, unit_of_measurement="%", mode=selector.NumberSelectorMode.SLIDER
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
