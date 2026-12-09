"""One calendar per WeAccess site: guest accesses and passage times."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
import logging
from zoneinfo import ZoneInfo

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import WeAccessConfigEntry, WeAccessCoordinator
from .api import Door, GuestAccess, PassageDay, WeAccessAuthError, WeAccessError
from .entity import site_device

_LOGGER = logging.getLogger(__name__)
SCHEDULE_CHUNK_DAYS = 366  # the API's maximum span per request
MAX_RANGE_DAYS = 3 * 366  # beyond this a calendar view is not useful
PARALLEL_REQUESTS = 4


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if entry.runtime_data.api.account_mode:
        return  # no guest accesses or passage times for app accounts yet
    async_add_entities([WeAccessAccessCalendar(entry.runtime_data, entry.title)])


def _parse_instant(value: str) -> datetime | None:
    """ISO string -> aware datetime; a missing offset is taken as UTC."""
    try:
        parsed = dt_util.parse_datetime(value)
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _guest_event(g: GuestAccess) -> CalendarEvent | None:
    start = _parse_instant(g.valid_from)
    end = _parse_instant(g.valid_to)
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


def passage_events(door_id: str, door: Door, tz_name: str | None, days: list[PassageDay]) -> list[CalendarEvent]:
    try:
        tz = ZoneInfo(tz_name) if tz_name else dt_util.get_default_time_zone()
    except (KeyError, ValueError):
        tz = dt_util.get_default_time_zone()
    out: list[CalendarEvent] = []
    for d in days:
        try:
            day = date.fromisoformat(d.date)
            s = datetime.combine(day, time.fromisoformat(d.start_time), tz)
            e = datetime.combine(day, time.fromisoformat(d.end_time), tz)
        except ValueError:
            continue
        if e <= s:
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


class WeAccessAccessCalendar(CoordinatorEntity[WeAccessCoordinator], CalendarEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "access"

    def __init__(self, coordinator: WeAccessCoordinator, title: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"site_{coordinator.site_id}_access"
        self._attr_device_info = site_device(coordinator, title)

    @property
    def event(self) -> CalendarEvent | None:
        """Current or next event, from data the coordinator already holds."""
        now = dt_util.now()
        candidates: list[CalendarEvent] = [
            ev
            for g in self.coordinator.guests or []
            if g.status != "cancelled" and (ev := _guest_event(g)) is not None
        ]
        doors = self.coordinator.data or {}
        for door_id, (tz_name, days) in self.coordinator.passage_soon.items():
            if door_id in doors:
                candidates.extend(passage_events(door_id, doors[door_id], tz_name, days))
        upcoming = [ev for ev in candidates if ev.end > now]
        return min(upcoming, key=lambda ev: ev.start, default=None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        try:
            guests = await self.coordinator.api.guest_accesses(include_ended=True)
        except WeAccessAuthError as err:
            # Ask for a new sign-in instead of failing the calendar view.
            self.coordinator.config_entry.async_start_reauth(hass)
            raise HomeAssistantError("WeAccess sign-in expired") from err
        except WeAccessError as err:
            _LOGGER.warning("WeAccess guest list unavailable, showing the last known list: %s", err)
            guests = self.coordinator.guests
        for g in guests or []:
            ev = _guest_event(g)
            if ev is not None and ev.end > start_date and ev.start < end_date:
                events.append(ev)
        events.extend(await self._passage_events(start_date, end_date))
        return sorted(events, key=lambda ev: ev.start)

    async def _passage_events(self, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        # Schedule dates are local to each door's time zone; pad a day on
        # both ends and filter by instant afterwards.
        first = dt_util.as_utc(start_date).date() - timedelta(days=1)
        last = dt_util.as_utc(end_date).date() + timedelta(days=1)
        if (last - first).days > MAX_RANGE_DAYS:
            last = first + timedelta(days=MAX_RANGE_DAYS)
        chunks: list[tuple[date, date]] = []
        cur = first
        while cur <= last:
            chunk_end = min(cur + timedelta(days=SCHEDULE_CHUNK_DAYS - 1), last)
            chunks.append((cur, chunk_end))
            cur = chunk_end + timedelta(days=1)

        doors = {
            door_id: door
            for door_id, door in (self.coordinator.data or {}).items()
            if door.passage_enabled and door.passage_windows > 0
        }
        limiter = asyncio.Semaphore(PARALLEL_REQUESTS)

        async def fetch(door_id: str, a: date, b: date) -> list[CalendarEvent]:
            async with limiter:
                try:
                    tz_name, days = await self.coordinator.api.passage_days(door_id, a.isoformat(), b.isoformat())
                except WeAccessAuthError:
                    raise
                except WeAccessError as err:
                    _LOGGER.debug("Passage schedule for %s unavailable: %s", door_id, err)
                    return []
            return passage_events(door_id, doors[door_id], tz_name, days)

        results = await asyncio.gather(*(fetch(d, a, b) for d in doors for a, b in chunks))
        return [ev for evs in results for ev in evs if ev.end > start_date and ev.start < end_date]
