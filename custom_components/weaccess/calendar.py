"""One calendar per WeAccess site: guest accesses and passage times."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
import logging
from zoneinfo import ZoneInfo

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import WeAccessConfigEntry, WeAccessCoordinator
from .api import GuestAccess, WeAccessAuthError, WeAccessError
from .entity import site_device

_LOGGER = logging.getLogger(__name__)
MAX_PASSAGE_DAYS = 62


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([WeAccessAccessCalendar(entry.runtime_data, entry.title)])


def _guest_event(g: GuestAccess) -> CalendarEvent | None:
    start = dt_util.parse_datetime(g.valid_from)
    end = dt_util.parse_datetime(g.valid_to)
    if start is None or end is None or end <= start:
        return None
    lines = [f"Code: {g.code_masked}" if g.code_masked else "Code: hidden"]
    for d in g.doors:
        on_lock = {True: "on the lock", False: "not on the lock yet"}.get(d.on_lock, "status unknown")
        lines.append(f"{d.door_name}: {on_lock}")
    if g.status == "cancelled":
        lines.append("Cancelled")
    return CalendarEvent(
        start=dt_util.as_local(start),
        end=dt_util.as_local(end),
        summary=f"Guest: {g.name}" if g.name else "Guest access",
        description="\n".join(lines),
        uid=f"guest_{g.visit_id}",
    )


class WeAccessAccessCalendar(CoordinatorEntity[WeAccessCoordinator], CalendarEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "access"

    def __init__(self, coordinator: WeAccessCoordinator, title: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"site_{coordinator.site_id}_access"
        self._attr_device_info = site_device(coordinator, title)

    @property
    def event(self) -> CalendarEvent | None:
        """The current or next guest access (passage times only in the calendar view)."""
        now = dt_util.now()
        upcoming = [
            ev
            for g in self.coordinator.guests or []
            if g.status != "cancelled" and (ev := _guest_event(g)) is not None and ev.end > now
        ]
        return min(upcoming, key=lambda ev: ev.start, default=None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        try:
            guests = await self.coordinator.api.guest_accesses(include_ended=True)
        except WeAccessError:
            guests = self.coordinator.guests
        for g in guests or []:
            ev = _guest_event(g)
            if ev is not None and ev.end > start_date and ev.start < end_date:
                events.append(ev)
        events.extend(await self._passage_events(start_date, end_date))
        return sorted(events, key=lambda ev: ev.start)

    async def _passage_events(self, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        first: date = dt_util.as_local(start_date).date() - timedelta(days=1)
        last: date = min(dt_util.as_local(end_date).date(), first + timedelta(days=MAX_PASSAGE_DAYS))
        out: list[CalendarEvent] = []
        for door_id, door in (self.coordinator.data or {}).items():
            if not door.passage_enabled or door.passage_windows == 0:
                continue
            try:
                tz_name, days = await self.coordinator.api.passage_days(
                    door_id, first.isoformat(), last.isoformat()
                )
            except WeAccessAuthError:
                raise
            except WeAccessError as err:
                _LOGGER.debug("Passage schedule for %s unavailable: %s", door_id, err)
                continue
            try:
                tz = ZoneInfo(tz_name) if tz_name else dt_util.get_default_time_zone()
            except (KeyError, ValueError):
                tz = dt_util.get_default_time_zone()
            for d in days:
                try:
                    day = date.fromisoformat(d.date)
                    s = datetime.combine(day, time.fromisoformat(d.start_time), tz)
                    e = datetime.combine(day, time.fromisoformat(d.end_time), tz)
                except ValueError:
                    continue
                if e <= s or e <= start_date or s >= end_date:
                    continue
                out.append(
                    CalendarEvent(
                        start=dt_util.as_local(s),
                        end=dt_util.as_local(e),
                        summary=f"Passage: {door.name}",
                        description="Door stays unlocked",
                        uid=f"passage_{door_id}_{d.date}",
                    )
                )
        return out
