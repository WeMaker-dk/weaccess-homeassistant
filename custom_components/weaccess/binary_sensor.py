"""Gateway connection, low battery and door contact per lock."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import WeAccessConfigEntry
from .const import DEFAULT_LOW_BATTERY, DOMAIN, OPT_LOW_BATTERY
from .entity import WeAccessDoorEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    entities: list[BinarySensorEntity] = []
    for door_id, door in coordinator.data.items():
        entities.append(WeAccessGatewayOnline(coordinator, door_id))
        entities.append(WeAccessLowBattery(coordinator, door_id))
        if door.door_open is not None:
            # Only locks that actually report a door sensor get the entity.
            entities.append(WeAccessDoorOpen(coordinator, door_id))
        elif door.status_supported:
            # Drop the entity an earlier version created for every lock (only
            # when the status was actually read and has no door sensor).
            stale = registry.async_get_entity_id("binary_sensor", DOMAIN, f"{door_id}_door")
            if stale:
                registry.async_remove(stale)
    # Door sensor from open/closed events: for doors that sent one, or that
    # had the entity before (its last state is restored after a restart).
    contact_added: set[str] = set()
    for door_id in coordinator.data:
        if door_id in coordinator.door_contact or registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{door_id}_door_contact"
        ):
            contact_added.add(door_id)
            entities.append(WeAccessDoorContact(coordinator, door_id))
    async_add_entities(entities)

    @callback
    def _add_new_contacts() -> None:
        # A door sensor shows up later (first event after setup).
        new = [
            d for d in coordinator.door_contact if d not in contact_added and d in (coordinator.data or {})
        ]
        if new:
            contact_added.update(new)
            async_add_entities(WeAccessDoorContact(coordinator, d) for d in new)

    entry.async_on_unload(coordinator.async_add_listener(_add_new_contacts))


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


class WeAccessLowBattery(WeAccessDoorEntity, BinarySensorEntity):
    """On when the battery is at or below the limit set in the options."""

    _attr_translation_key = "low_battery"
    _attr_device_class = BinarySensorDeviceClass.BATTERY

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_low_battery"

    @property
    def _limit(self) -> int:
        return int(self.coordinator.config_entry.options.get(OPT_LOW_BATTERY, DEFAULT_LOW_BATTERY))

    @property
    def available(self) -> bool:
        return super().available and self.door is not None and self.door.battery_percent is not None

    @property
    def is_on(self) -> bool | None:
        door = self.door
        if door is None or door.battery_percent is None:
            return None
        return door.battery_percent <= self._limit

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        return {"limit_percent": self._limit}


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


class WeAccessDoorContact(WeAccessDoorEntity, BinarySensorEntity, RestoreEntity):
    """Door open/closed from the lock's door sensor events (sent by the
    gateway, usually within seconds to a few minutes)."""

    _attr_device_class = BinarySensorDeviceClass.DOOR
    _attr_translation_key = "door_contact"

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_door_contact"
        self._restored: bool | None = None
        self._restored_at: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self._restored = last.state == "on"
            changed = last.attributes.get("changed_at")
            self._restored_at = dt_util.parse_datetime(changed) if isinstance(changed, str) else None

    @property
    def is_on(self) -> bool | None:
        known = self.coordinator.door_contact.get(self._door_id)
        # An older event (re-read after a restart) never beats the restored state.
        if known is not None and (self._restored_at is None or known[1] >= self._restored_at):
            return known[0]
        return self._restored if self._restored is not None else (known[0] if known else None)

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        known = self.coordinator.door_contact.get(self._door_id)
        if known is not None and (self._restored_at is None or known[1] >= self._restored_at):
            return {"changed_at": known[1].isoformat()}
        return {"changed_at": self._restored_at.isoformat()} if self._restored_at else None
