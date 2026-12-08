"""Lock platform. Uses the reported state when the lock has one, else assumed.

With "require code" on (integration options), unlocking from Home Assistant
needs that code. Locking never does, so automations can always lock.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .api import WeAccessError
from .config_flow import code_matches
from .const import OPT_REQUIRE_CODE
from .entity import WeAccessDoorEntity
from .errors import api_error, invalid


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WeAccessLock(coordinator, door_id) for door_id in coordinator.data)


class WeAccessLock(WeAccessDoorEntity, LockEntity):
    _attr_name = None

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_lock"

    @property
    def code_format(self) -> str | None:
        # Empty is allowed so locking needs no code; unlocking is checked below.
        if self.coordinator.config_entry.options.get(OPT_REQUIRE_CODE):
            return r"^(|[0-9]{4,8})$"
        return None

    @property
    def _known_state(self) -> str | None:
        door = self.door
        if door is None or door.lock_state not in ("locked", "unlocked"):
            return None
        return door.lock_state

    @property
    def assumed_state(self) -> bool:
        # Without a reported state, show both lock and unlock buttons.
        return self._known_state is None

    @property
    def is_locked(self) -> bool | None:
        state = self._known_state
        return None if state is None else state == "locked"

    async def _command(self, action: str) -> None:
        try:
            await self.coordinator.api.command(self._door_id, action)
        except WeAccessError as err:
            # Surface the failure; never retry an unlock automatically.
            raise api_error(action, err) from err
        # Ask the lock for its state on the refresh below, not 15 min later.
        self.coordinator.api.refresh_status_soon(self._door_id)
        # Accepted only means queued; the reported state follows on the next
        # refresh (auto-lock may already have relocked by then).
        await self.coordinator.async_request_refresh()

    async def async_lock(self, **kwargs: Any) -> None:
        await self._command("lock")

    async def async_unlock(self, **kwargs: Any) -> None:
        options = self.coordinator.config_entry.options
        if options.get(OPT_REQUIRE_CODE) and not await self.hass.async_add_executor_job(
            code_matches, kwargs.get("code"), dict(options)
        ):
            raise invalid("wrong_code")
        await self._command("unlock")
