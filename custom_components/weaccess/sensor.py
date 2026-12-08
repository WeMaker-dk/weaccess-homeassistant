"""Battery and guest codes per lock, and guest accesses per site."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import WeAccessConfigEntry, WeAccessCoordinator
from .api import GuestAccess
from .entity import WeAccessDoorEntity, site_device

# Ended guests stay in the overview this long, so a code that just expired
# does not silently vanish.
RECENTLY_ENDED = timedelta(hours=24)


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = []
    for door_id in coordinator.data:
        entities.append(WeAccessBattery(coordinator, door_id))
        entities.append(WeAccessDoorGuests(coordinator, door_id))
    entities.append(WeAccessGuestAccesses(coordinator, entry.title))
    async_add_entities(entities)


def _instant(value: str) -> datetime | None:
    try:
        parsed = dt_util.parse_datetime(value)
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _local_text(value: str) -> str:
    parsed = _instant(value)
    return dt_util.as_local(parsed).strftime("%Y-%m-%d %H:%M") if parsed else value


def _in_overview(g: GuestAccess) -> bool:
    if g.status in ("active", "upcoming"):
        return True
    end = _instant(g.valid_to)
    return g.status == "ended" and end is not None and dt_util.utcnow() - end <= RECENTLY_ENDED


def guest_rows(guests: list[GuestAccess], door_id: str | None = None) -> list[dict[str, Any]]:
    """Overview rows, soonest first; only one lock's guests when door_id is given."""
    rows: list[dict[str, Any]] = []
    for g in guests:
        if not _in_overview(g):
            continue
        doors = [d for d in g.doors if door_id is None or d.door_id == door_id]
        if door_id is not None and not doors:
            continue
        rows.append(
            {
                "name": g.name,
                "code": g.code_masked,
                "status": g.status,
                "from": _local_text(g.valid_from),
                "to": _local_text(g.valid_to),
                "guest_id": g.visit_id,
                "locks": {d.door_name: d.on_lock for d in doors},
            }
        )
    order = {"active": 0, "upcoming": 1, "ended": 2}
    rows.sort(key=lambda r: (order.get(r["status"], 3), r["from"]))
    return rows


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


class WeAccessDoorGuests(WeAccessDoorEntity, SensorEntity):
    """Guest codes on this lock: state = active now, list in the attributes."""

    _attr_translation_key = "door_guests"

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_guests"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.guests is not None

    @property
    def native_value(self) -> int | None:
        rows = guest_rows(self.coordinator.guests or [], self._door_id)
        return sum(1 for r in rows if r["status"] == "active")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"guests": guest_rows(self.coordinator.guests or [], self._door_id)}


class WeAccessGuestAccesses(CoordinatorEntity[WeAccessCoordinator], SensorEntity):
    """Active guest accesses on the site; the full overview in the attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "guest_accesses"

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
        return {"scope": "site", "guests": guest_rows(self.coordinator.guests or [])}
