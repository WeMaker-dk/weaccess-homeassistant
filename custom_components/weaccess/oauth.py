"""WeAccess app account sign-in: OAuth2 authorization code + PKCE.

The client id is built in and public (no secret); the login page is
weaccess.net/connect and the redirect goes through my.home-assistant.io.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import LocalOAuth2ImplementationWithPkce

from .const import DOMAIN, OAUTH_AUTHORIZE_URL, OAUTH_CLIENT_ID, OAUTH_SCOPES, OAUTH_TOKEN_URL


class WeAccessOAuth2Implementation(LocalOAuth2ImplementationWithPkce):
    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass, DOMAIN, OAUTH_CLIENT_ID, OAUTH_AUTHORIZE_URL, OAUTH_TOKEN_URL)

    @property
    def name(self) -> str:
        return "WeAccess"

    @property
    def extra_authorize_data(self) -> dict:
        data: dict = {"scope": OAUTH_SCOPES}
        data.update(super().extra_authorize_data)
        return data


async def async_ensure_implementation(hass: HomeAssistant) -> None:
    """Register the built-in sign-in unless it already is.

    Needed in the config flow too: on a fresh installation the flow runs
    before the integration is set up, so async_setup has not registered it.
    """
    from homeassistant.helpers import config_entry_oauth2_flow

    implementations = await config_entry_oauth2_flow.async_get_implementations(hass, DOMAIN)
    if not any(isinstance(i, WeAccessOAuth2Implementation) for i in implementations.values()):
        config_entry_oauth2_flow.async_register_implementation(hass, DOMAIN, WeAccessOAuth2Implementation(hass))
