"""Auto-lock delay (seconds, 0 = off)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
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
    async_add_entities(WeAccessAutoLock(coordinator, door_id) for door_id in coordinator.data)


class WeAccessAutoLock(WeAccessDoorEntity, NumberEntity):
    _attr_translation_key = "auto_lock"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 3600
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_auto_lock"

    @property
    def native_value(self) -> float | None:
        door = self.door
        return None if door is None or door.auto_lock_seconds is None else door.auto_lock_seconds

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.api.set_auto_lock(self._door_id, int(value))
        except WeAccessError as err:
            raise HomeAssistantError(f"WeAccess auto-lock failed: {err}") from err
        await self.coordinator.async_request_refresh()
