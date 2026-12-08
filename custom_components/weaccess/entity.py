"""Shared base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import WeAccessCoordinator
from .api import Door
from .const import DOMAIN


def site_device(coordinator: WeAccessCoordinator, title: str) -> DeviceInfo:
    """The site itself as a device, for entities that are not about one door."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"site_{coordinator.site_id}")},
        name=title,
        manufacturer="WeAccess",
        model="WeAccess site",
        entry_type=DeviceEntryType.SERVICE,
    )


class WeAccessDoorEntity(CoordinatorEntity[WeAccessCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: WeAccessCoordinator, door_id: str) -> None:
        super().__init__(coordinator)
        self._door_id = door_id
        door = self.door
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, door_id)},
            name=door.name if door else door_id,
            manufacturer="WeAccess",
            model="WeAccess smart lock",
        )

    @property
    def door(self) -> Door | None:
        return (self.coordinator.data or {}).get(self._door_id)

    @property
    def available(self) -> bool:
        return super().available and self.door is not None
