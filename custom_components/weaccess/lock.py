"""Lock platform. State is assumed until the WeAccess state endpoint exists."""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .api import WeAccessError
from .entity import WeAccessDoorEntity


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
            raise HomeAssistantError(f"WeAccess {action} failed: {err}") from err
        # Accepted only means queued; the reported state follows on the next
        # refresh (auto-lock may already have relocked by then).
        await self.coordinator.async_request_refresh()

    async def async_lock(self, **kwargs: Any) -> None:
        await self._command("lock")

    async def async_unlock(self, **kwargs: Any) -> None:
        await self._command("unlock")
