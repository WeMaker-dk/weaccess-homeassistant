"""Battery per lock, and the number of guest accesses per site."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import WeAccessConfigEntry, WeAccessCoordinator
from .entity import WeAccessDoorEntity, site_device


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [WeAccessBattery(coordinator, door_id) for door_id in coordinator.data]
    entities.append(WeAccessGuestAccesses(coordinator, entry.title))
    async_add_entities(entities)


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


class WeAccessGuestAccesses(CoordinatorEntity[WeAccessCoordinator], SensorEntity):
    """Active guest accesses now; upcoming ones are listed in the attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "guest_accesses"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: WeAccessCoordinator, title: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"site_{coordinator.site_id}_guest_accesses"
        self._attr_device_info = site_device(coordinator, title)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.guests is not None

    @property
    def native_value(self) -> int | None:
        guests = self.coordinator.guests
        return None if guests is None else sum(1 for g in guests if g.status == "active")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        guests = [g for g in self.coordinator.guests or [] if g.status in ("active", "upcoming")]
        return {
            "guests": [
                {
                    "name": g.name,
                    "guest_id": g.visit_id,
                    "code": g.code_masked,
                    "status": g.status,
                    "from": g.valid_from,
                    "to": g.valid_to,
                    "locks": {d.door_name: d.on_lock for d in g.doors},
                }
                for g in guests
            ]
        }
