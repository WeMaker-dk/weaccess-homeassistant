"""Passage schedule on/off (the door's free-access time windows)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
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
    async_add_entities(WeAccessPassageSchedule(coordinator, door_id) for door_id in coordinator.data)


class WeAccessPassageSchedule(WeAccessDoorEntity, SwitchEntity):
    """Turns the door's passage schedule on or off.

    This is the schedule switch, not a live "door is open" state: with no
    time windows set up on weaccess.net it changes nothing at the door.
    """

    _attr_translation_key = "passage_schedule"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_passage_schedule"

    @property
    def available(self) -> bool:
        return super().available and self.door is not None and self.door.passage_enabled is not None

    @property
    def is_on(self) -> bool | None:
        # A door that never had passage set up reports "enabled" with no time
        # windows; that does nothing at the door, so show it as off.
        door = self.door
        if door is None or door.passage_enabled is None:
            return None
        return door.passage_enabled and door.passage_windows > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"time_windows": self.door.passage_windows if self.door else 0}

    async def _set(self, enabled: bool) -> None:
        try:
            await self.coordinator.api.set_passage(self._door_id, enabled)
        except WeAccessError as err:
            raise HomeAssistantError(f"WeAccess passage schedule failed: {err}") from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
