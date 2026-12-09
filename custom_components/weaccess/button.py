"""Separate "Unlock" and "Lock" buttons per door, and "Keep unlocked".

Home Assistant shows a lock as one button that flips between Lock and Unlock
with the state; these two never change, which is clearer. A press runs the
lock entity's own command (same progress, state and safety as the lock), so
nothing here talks to WeAccess directly. Without the unlock code option only:
with "require code" on, an unlock button would bypass the code.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.util import dt as dt_util
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .const import DOMAIN, OPT_REQUIRE_CODE
from .entity import WeAccessDoorEntity
from .hold import next_occurrence
from .time import DEFAULT_UNTIL


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    require_code = bool(entry.options.get(OPT_REQUIRE_CODE))
    entities: list[ButtonEntity] = []
    for door_id in coordinator.data:
        entities.append(WeAccessCommandButton(coordinator, door_id, "lock"))
        if require_code:
            for suffix in ("unlock_button", "keep_unlocked_button"):
                stale = registry.async_get_entity_id("button", DOMAIN, f"{door_id}_{suffix}")
                if stale:
                    registry.async_remove(stale)
        else:
            entities.append(WeAccessCommandButton(coordinator, door_id, "unlock"))
            entities.append(WeAccessKeepUnlockedButton(coordinator, door_id))
    async_add_entities(entities)


class WeAccessCommandButton(WeAccessDoorEntity, ButtonEntity):
    def __init__(self, coordinator, door_id: str, action: str) -> None:
        super().__init__(coordinator, door_id)
        self._action = action
        self._attr_translation_key = action
        self._attr_icon = "mdi:lock-open-variant" if action == "unlock" else "mdi:lock"
        self._attr_unique_id = f"{door_id}_{action}_button"

    async def async_press(self) -> None:
        registry = er.async_get(self.hass)
        lock_entity_id = registry.async_get_entity_id(LOCK_DOMAIN, DOMAIN, f"{self._door_id}_lock")
        if lock_entity_id is None:
            return
        # Through the lock entity: one command path, errors shown as usual.
        await self.hass.services.async_call(
            LOCK_DOMAIN, self._action, {ATTR_ENTITY_ID: lock_entity_id}, blocking=True
        )


class WeAccessKeepUnlockedButton(WeAccessDoorEntity, ButtonEntity):
    """Unlock now and keep unlocked until the time in "Keep unlocked until"."""

    _attr_translation_key = "keep_unlocked"
    _attr_icon = "mdi:lock-clock"

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_keep_unlocked_button"

    async def async_press(self) -> None:
        chosen = self.coordinator.keep_unlocked_time.get(self._door_id, DEFAULT_UNTIL)
        until = next_occurrence(chosen, dt_util.utcnow())
        await self.coordinator.unlock_hold.async_start(self._door_id, until)
