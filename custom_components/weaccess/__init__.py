"""WeAccess integration for Home Assistant (prototype)."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import Door, WeAccessApi, WeAccessAuthError, WeAccessError
from .const import (
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_PARTNER_KEY,
    CONF_SITE_ID,
    DEFAULT_BASE_URL,
    SCAN_INTERVAL_SECONDS,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.LOCK, Platform.NUMBER]


class WeAccessCoordinator(DataUpdateCoordinator[dict[str, Door]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: WeAccessApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="WeAccess",
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.api = api

    async def _async_update_data(self) -> dict[str, Door]:
        try:
            return await self.api.doors()
        except WeAccessAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except WeAccessError as err:
            raise UpdateFailed(str(err)) from err


type WeAccessConfigEntry = ConfigEntry[WeAccessCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: WeAccessConfigEntry) -> bool:
    api = WeAccessApi(
        async_get_clientsession(hass),
        entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        entry.data[CONF_PARTNER_KEY],
        entry.data[CONF_API_KEY],
        entry.data[CONF_SITE_ID],
    )
    coordinator = WeAccessCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WeAccessConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
