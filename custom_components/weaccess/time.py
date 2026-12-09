"""The end time for the "Keep unlocked" button (per door, default 16:00).

Only a setting kept in Home Assistant: nothing is sent to WeAccess until
"Keep unlocked" is pressed.
"""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import WeAccessConfigEntry
from .const import DOMAIN, OPT_REQUIRE_CODE
from .entity import WeAccessDoorEntity

DEFAULT_UNTIL = time(16, 0)


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if entry.options.get(OPT_REQUIRE_CODE):
        # The button is not offered when unlocking needs a code.
        registry = er.async_get(hass)
        for door_id in coordinator.data:
            stale = registry.async_get_entity_id("time", DOMAIN, f"{door_id}_keep_unlocked_until")
            if stale:
                registry.async_remove(stale)
        return
    async_add_entities(WeAccessKeepUnlockedUntil(coordinator, door_id) for door_id in coordinator.data)


class WeAccessKeepUnlockedUntil(WeAccessDoorEntity, TimeEntity, RestoreEntity):
    _attr_translation_key = "keep_unlocked_until"
    _attr_icon = "mdi:clock-end"

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_keep_unlocked_until"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        value = DEFAULT_UNTIL
        last = await self.async_get_last_state()
        if last is not None and last.state not in ("unknown", "unavailable"):
            try:
                value = time.fromisoformat(last.state)
            except ValueError:
                pass
        self.coordinator.keep_unlocked_time[self._door_id] = value

    @property
    def native_value(self) -> time | None:
        return self.coordinator.keep_unlocked_time.get(self._door_id, DEFAULT_UNTIL)

    async def async_set_value(self, value: time) -> None:
        self.coordinator.keep_unlocked_time[self._door_id] = value.replace(second=0, microsecond=0)
        self.async_write_ha_state()
