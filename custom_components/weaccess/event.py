"""Door events (who unlocked, and how) as Home Assistant event entities."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .entity import WeAccessDoorEntity

# "failed": a refused attempt (e.g. a wrong PIN), whatever it tried to do.
EVENT_TYPES = ["unlock", "lock", "door_opened", "door_closed", "failed", "other"]


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WeAccessDoorActivity(coordinator, door_id) for door_id in coordinator.data)


class WeAccessDoorActivity(WeAccessDoorEntity, EventEntity):
    _attr_translation_key = "activity"
    _attr_event_types = EVENT_TYPES

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_activity"

    @callback
    def _handle_coordinator_update(self) -> None:
        for e in self.coordinator.new_events:
            if e.door_id != self._door_id:
                continue
            self._trigger_event(
                event_type(e.action, e.success),
                {
                    "method": e.method,
                    "success": e.success,
                    "user_name": e.user_name,
                    "guest_id": e.guest_id,
                    "credential": e.credential,
                    "credential_hint": e.credential_hint,
                    "at": e.at,
                },
            )
            # One state write per event, so automations see every event.
            self.async_write_ha_state()
        super()._handle_coordinator_update()


def event_type(action: str, success: bool) -> str:
    if action == "doorOpened":
        return "door_opened"
    if action == "doorClosed":
        return "door_closed"
    if not success:
        return "failed"
    return action if action in ("unlock", "lock") else "other"
