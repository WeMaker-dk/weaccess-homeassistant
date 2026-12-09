"""Lock platform. Uses the reported state when the lock has one, else assumed.

With "require code" on (integration options), unlocking from Home Assistant
needs that code. Locking never does, so automations can always lock.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.lock import LockEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from . import WeAccessConfigEntry
from .api import WeAccessError
from .config_flow import code_matches
from .const import OPT_REQUIRE_CODE
from .entity import WeAccessDoorEntity
from .errors import api_error, invalid

# After an unlock the cloud still reports the old "locked" for a while: the
# real state is asked for once the door has had time to relock by itself.
RELOCK_CHECK_SECONDS = 30
RELOCK_CHECK_SLACK_SECONDS = 10
HOLD_SAFETY_SECONDS = 300


async def async_setup_entry(
    hass: HomeAssistant, entry: WeAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(WeAccessLock(coordinator, door_id) for door_id in coordinator.data)


class WeAccessLock(WeAccessDoorEntity, LockEntity):
    _attr_name = None

    def __init__(self, coordinator, door_id: str) -> None:
        super().__init__(coordinator, door_id)
        self._attr_unique_id = f"{door_id}_lock"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.unlock_hold.async_add_listener(self.async_write_ha_state))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        until = self.coordinator.unlock_hold.until(self._door_id)
        return {"unlocked_until": until.isoformat()} if until else None

    @property
    def available(self) -> bool:
        # Without a gateway the lock cannot be reached from here at all.
        door = self.door
        return super().available and (door is None or door.has_gateway is not False)

    @property
    def code_format(self) -> str | None:
        # Empty is allowed so locking needs no code; unlocking is checked below.
        if self.coordinator.config_entry.options.get(OPT_REQUIRE_CODE):
            return r"^(|[0-9]{4,8})$"
        return None

    @property
    def _known_state(self) -> str | None:
        door = self.door
        if door is None or door.lock_state not in ("locked", "unlocked"):
            return None
        return door.lock_state

    @property
    def assumed_state(self) -> bool:
        # Always: Home Assistant then shows separate Lock and Unlock buttons
        # instead of one button that flips with the state (confusing), and
        # the state stays visible next to them.
        return True

    @property
    def is_locked(self) -> bool | None:
        state = self._known_state
        return None if state is None else state == "locked"

    async def async_will_remove_from_hass(self) -> None:
        self._cancel_relock_check()
        await super().async_will_remove_from_hass()

    def _cancel_relock_check(self) -> None:
        cancel = getattr(self, "_relock_check", None)
        if cancel is not None:
            cancel()
        self._relock_check = None

    @callback
    def _check_relock(self, _now: Any) -> None:
        self._relock_check = None
        # Fresh read first (cache dropped), then lift the hold for that read.
        self.coordinator.api.refresh_status_soon(self._door_id)
        self.coordinator.lock_state_hold.pop(self._door_id, None)
        self.hass.async_create_task(self.coordinator.async_request_refresh())

    async def _command(self, action: str) -> None:
        # Shows "Unlocking…/Locking…" while WeAccess talks to the lock
        # (it can take up to a minute when the gateway is busy).
        self._attr_is_unlocking = action == "unlock"
        self._attr_is_locking = action == "lock"
        self.async_write_ha_state()
        sent_at = self.hass.loop.time()
        try:
            await self.coordinator.api.command(self._door_id, action)
        except WeAccessError as err:
            if action == "unlock" and not err.not_sent and not err.key:
                # Outcome unknown (or the call was cut off): the door may be open.
                self._hold_state("unknown")
            # Surface the failure; never retry an unlock automatically.
            raise api_error(action, err) from err
        except BaseException:
            # Cancelled after the command may have left: treat like unknown.
            if action == "unlock":
                self._hold_state("unknown")
            raise
        finally:
            self._attr_is_unlocking = False
            self._attr_is_locking = False
            self.async_write_ha_state()
        if action == "unlock":
            # App account: the lock itself confirmed it opened. Partner key:
            # only queued, so the state is not known yet.
            self._hold_state("unlocked" if self.coordinator.api.account_mode else "unknown")
            return
        # Locked: the stale "unlocked worry" is over; ask for the state now.
        self._cancel_relock_check()
        self.coordinator.lock_state_hold.pop(self._door_id, None)
        # A lock that went through ends "Keep unlocked" (auto-lock put back);
        # started first so a failing refresh cannot skip it.
        self.coordinator.unlock_hold.async_lock_done(self._door_id, sent_at)
        self.coordinator.api.refresh_status_soon(self._door_id)
        await self.coordinator.async_request_refresh()

    def _hold_state(self, state: str) -> None:
        """Show this state (unlocked/unknown) until the door has had time to
        relock, then ask the lock.

        A status read right after an unlock still says "locked" (stale cloud
        value); ordinary polls in between must not bring it back.
        """
        self._cancel_relock_check()
        door = self.door
        auto = door.auto_lock_seconds if door is not None else None
        delay = (auto if auto and auto > 0 else RELOCK_CHECK_SECONDS) + RELOCK_CHECK_SLACK_SECONDS
        # Lifted by _check_relock (which asks the lock first); the deadline
        # is only a safety net in case that callback never runs.
        self.coordinator.lock_state_hold[self._door_id] = (
            dt_util.utcnow() + timedelta(seconds=delay + HOLD_SAFETY_SECONDS),
            state,
        )
        self.coordinator.api.forget_lock_state(self._door_id)
        if door is not None:
            door.lock_state = state
        self._relock_check = async_call_later(self.hass, delay + 1, self._check_relock)
        self.async_write_ha_state()

    async def async_lock(self, **kwargs: Any) -> None:
        await self._command("lock")

    async def async_unlock(self, **kwargs: Any) -> None:
        options = self.coordinator.config_entry.options
        if options.get(OPT_REQUIRE_CODE) and not await self.hass.async_add_executor_job(
            code_matches, kwargs.get("code"), dict(options)
        ):
            raise invalid("wrong_code")
        await self._command("unlock")
