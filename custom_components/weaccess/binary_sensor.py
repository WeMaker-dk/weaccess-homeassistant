"""Gateway connection and door contact (need the WeAccess door status endpoint)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .const import DOMAIN
from .entity import WeAccessDoorEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    entities: list[BinarySensorEntity] = []
    for door_id, door in coordinator.data.items():
        entities.append(WeAccessGatewayOnline(coordinator, door_id))
        if door.door_open is not None:
            # Only locks that actually report a door sensor get the entity.
            entities.append(WeAccessDoorOpen(coordinator, door_id))
        else:
            # Drop the entity an earlier version created for every lock.
            stale = registry.async_get_entity_id("binary_sensor", DOMAIN, f"{door_id}_door")
            if stale:
                registry.async_remove(stale)
    async_add_entities(entities)


class WeAccessGatewayOnline(WeAccessDoorEntity, BinarySensorEntity):
    """On when the lock can be reached through its gateway."""

    _attr_translation_key = "gateway"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_gateway"

    @property
    def available(self) -> bool:
        return super().available and self.door is not None and self.door.gateway_online is not None

    @property
    def is_on(self) -> bool | None:
        return self.door.gateway_online if self.door else None


class WeAccessDoorOpen(WeAccessDoorEntity, BinarySensorEntity):
    """Door contact, only for locks with a door sensor."""

    _attr_device_class = BinarySensorDeviceClass.DOOR

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_door"

    @property
    def available(self) -> bool:
        return super().available and self.door is not None and self.door.door_open is not None

    @property
    def is_on(self) -> bool | None:
        return self.door.door_open if self.door else None
