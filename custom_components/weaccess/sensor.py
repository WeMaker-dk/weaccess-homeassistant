"""Battery level (needs the WeAccess door status endpoint)."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .entity import WeAccessDoorEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WeAccessBattery(coordinator, door_id) for door_id in coordinator.data)


class WeAccessBattery(WeAccessDoorEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_battery"

    @property
    def available(self) -> bool:
        return super().available and self.door is not None and self.door.battery_percent is not None

    @property
    def native_value(self) -> int | None:
        return self.door.battery_percent if self.door else None
