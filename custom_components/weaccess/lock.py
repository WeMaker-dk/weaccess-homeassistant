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
    _attr_assumed_state = True

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_lock"
        self._attr_is_locked = None

    async def _command(self, action: str) -> None:
        try:
            await self.coordinator.api.command(self._door_id, action)
        except WeAccessError as err:
            # Surface the failure; never retry an unlock automatically.
            raise HomeAssistantError(f"WeAccess {action} failed: {err}") from err
        # Accepted only means queued; auto-lock may relock. Real state comes
        # with the WeAccess state endpoint, so the state stays unknown here.

    async def async_lock(self, **kwargs: Any) -> None:
        await self._command("lock")

    async def async_unlock(self, **kwargs: Any) -> None:
        await self._command("unlock")
