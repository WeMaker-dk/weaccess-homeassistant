"""Passage schedule on/off (the door's free-access time windows)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WeAccessConfigEntry
from .api import WeAccessError
from homeassistant.util import dt as dt_util

from .calendar import passage_events
from .entity import WeAccessDoorEntity
from .errors import api_error

PASSAGE_MARGIN = timedelta(minutes=5)
WEEKDAYS = {1: "mon", 2: "tue", 3: "wed", 4: "thu", 5: "fri", 6: "sat", 7: "sun"}


def describe_window(w: dict[str, Any]) -> str:
    """One readable line per window, with its id for remove_passage_time."""
    kind = w.get("patternType")
    if kind == "WEEKLY":
        when = WEEKDAYS.get(w.get("weekday"), "?")
        if w.get("runEveryWeeks") == 2:
            when += " (every 2nd week)"
    elif kind in ("ONE_DAY", "YEARLY_DATE"):
        when = str(w.get("startDate"))
    elif kind in ("DATE_RANGE", "YEARLY_RANGE"):
        when = f"{w.get('startDate')}..{w.get('endDate')}"
    else:
        when = str(kind)
    if w.get("action") == "EXCLUDE":
        span = "closed"
    else:
        span = f"{w.get('startTime')}-{w.get('endTime')}"
    return f"#{w.get('id')} {when} {span}"


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if coordinator.api.account_mode:
        return  # no passage schedules for app accounts yet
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
        # Only doors with passage time windows set up on weaccess.net. Without
        # windows the switch would do nothing useful, and switching it would
        # still push an empty schedule to the lock (and "off" also locks it).
        door = self.door
        return (
            super().available
            and door is not None
            and door.passage_enabled is not None
            and door.passage_windows > 0
        )

    @property
    def is_on(self) -> bool | None:
        return self.door.passage_enabled if self.door else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        door = self.door
        if door is None:
            return {}
        return {
            "time_windows": door.passage_windows,
            "times": [describe_window(w) for w in door.passage_window_list],
            "passage_now": self._passage_now(door),
        }

    def _passage_now(self, door) -> bool | None:
        """True around a running passage time, None when not known.

        The window is widened by PASSAGE_MARGIN on both sides, because this
        attribute is only rewritten on each refresh. Automations that lock
        should act only on False.
        """
        if not door.passage_enabled:
            return False
        soon = self.coordinator.passage_soon.get(self._door_id)
        if soon is None:
            return None
        tz_name, days = soon
        now = dt_util.now()
        return any(
            ev.start - PASSAGE_MARGIN <= now < ev.end + PASSAGE_MARGIN
            for ev in passage_events(self._door_id, door, tz_name, days)
        )

    async def _set(self, enabled: bool) -> None:
        try:
            await self.coordinator.api.set_passage(self._door_id, enabled)
        except WeAccessError as err:
            raise api_error("passage_schedule", err) from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
