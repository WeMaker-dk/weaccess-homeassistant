"""Keep a door unlocked until a set time ("Keep unlocked until 16:00").

Auto-lock is turned off, the door is unlocked once, and at the set time the
door is locked and auto-lock is put back to what it was.

Safety rules:
- The unlock is sent once and never repeated, also not after a restart.
  Only locking is tried again (a few times).
- Every step is saved before the lock is changed, so a restart (or a crash)
  always knows what to put back. Phases: "preparing" (auto-lock may be off,
  nothing unlocked yet), "active" (held until the time), "restoring" (only
  auto-lock still to put back).
- One door, one step at a time: start, end and a manual lock never overlap.
- If the door cannot be locked, or auto-lock not put back, a notification
  says so.

Commands go straight to WeAccess (not through the lock entity), so a lock
that is unavailable in Home Assistant is never mistaken for "locked".
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from datetime import datetime, time, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import WeAccessAuthError, WeAccessError
from .const import DOMAIN
from .errors import api_error, invalid

if TYPE_CHECKING:
    from . import WeAccessCoordinator

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
LOCK_ATTEMPTS = 3
LOCK_RETRY_SECONDS = 20
RESTORE_ATTEMPTS = 3
RESTORE_RETRY_SECONDS = 10
RECOVER_DELAY = timedelta(seconds=20)
RETRY_AFTER_ERROR = timedelta(minutes=5)
MIN_AHEAD = timedelta(minutes=1)
MAX_AHEAD = timedelta(hours=25)  # next local occurrence, also across a DST change
STATE_SLACK = timedelta(minutes=5)

PREPARING = "preparing"
ACTIVE = "active"
RESTORING = "restoring"

TEXTS: dict[str, dict[str, str]] = {
    "da": {
        "title": "WeAccess: {door}",
        "not_locked": "{door} kunne ikke låses kl. {time}. Tjek døren, og lås den i appen eller på stedet.",
        "not_restored": "Auto-lås på {door} kunne ikke sættes tilbage til {seconds} sekunder. Vi prøver igen, når Home Assistant genstarter. Du kan også rette det under enheden eller i appen.",
        "failed": "Noget gik galt med Hold ulåst på {door}. Tjek døren og auto-lås i appen.",
    },
    "sv": {
        "title": "WeAccess: {door}",
        "not_locked": "{door} kunde inte låsas kl. {time}. Kontrollera dörren och lås den i appen eller på plats.",
        "not_restored": "Autolås på {door} kunde inte återställas till {seconds} sekunder. Vi försöker igen när Home Assistant startar om. Du kan också ändra det under enheten eller i appen.",
        "failed": "Något gick fel med Håll olåst på {door}. Kontrollera dörren och autolås i appen.",
    },
    "en": {
        "title": "WeAccess: {door}",
        "not_locked": "{door} could not be locked at {time}. Check the door and lock it in the app or on site.",
        "not_restored": "Auto-lock on {door} could not be set back to {seconds} seconds. We will try again when Home Assistant restarts. You can also change it on the device or in the app.",
        "failed": "Something went wrong with Keep unlocked on {door}. Check the door and auto-lock in the app.",
    },
}


def next_occurrence(hhmm: time, now: datetime) -> datetime:
    """The next local hh:mm after `now` (today, else tomorrow), in UTC."""
    tz = dt_util.get_default_time_zone()
    local_now = now.astimezone(tz)
    wanted = time(hhmm.hour, hhmm.minute)
    now_utc = dt_util.as_utc(now)
    for days in (0, 1, 2):
        # Compared in UTC. A time skipped by a DST change moves forward by the
        # change (02:30 becomes 03:30); a repeated one is its first occurrence.
        candidate = dt_util.as_utc(datetime.combine(local_now.date() + timedelta(days=days), wanted, tzinfo=tz))
        if candidate > now_utc:
            return candidate
    raise ValueError("no next occurrence")


class UnlockHoldManager:
    """Per config entry: doors held unlocked, saved across restarts."""

    def __init__(self, hass: HomeAssistant, coordinator: WeAccessCoordinator, entry_id: str) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self._store: Store[dict[str, dict[str, Any]]] = Store(hass, STORE_VERSION, f"{DOMAIN}.unlock_hold.{entry_id}")
        self._holds: dict[str, dict[str, Any]] = {}
        self._timers: dict[str, Callable[[], None]] = {}
        self._mutex: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._listeners: list[Callable[[], None]] = []
        self._gen = 0

    # ---- read ---------------------------------------------------------------
    def until(self, door_id: str) -> datetime | None:
        hold = self._holds.get(door_id)
        if hold is None or hold.get("phase") != ACTIVE:
            return None
        return dt_util.parse_datetime(str(hold.get("until")))

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)

        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    # ---- lifecycle ----------------------------------------------------------
    async def async_load(self) -> None:
        """Read saved holds. Call before the platforms; work starts a little later."""
        data = await self._store.async_load() or {}
        now = dt_util.utcnow()
        for door_id, saved in data.items():
            if not isinstance(saved, dict):
                continue
            self._gen += 1
            hold: dict[str, Any] = {**saved, "gen": self._gen}
            until = dt_util.parse_datetime(str(hold.get("until", "")))
            if hold.get("phase") == ACTIVE and until is not None:
                # Treated as unlocked before now: a lock from here on ends it.
                hold["unlocked_mono"] = asyncio.get_running_loop().time()
                self._holds[door_id] = hold
                self._hold_state(door_id, until)
                self._schedule(door_id, max(until, now + RECOVER_DELAY))
            else:
                # preparing / restoring (or unreadable): never unlock again,
                # only put auto-lock back.
                hold["phase"] = RESTORING
                self._holds[door_id] = hold
                self._schedule(door_id, now + RECOVER_DELAY)

    @callback
    def async_unload(self) -> None:
        """Stop timers and running work. Saved phases are picked up on next load."""
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()

    # ---- start --------------------------------------------------------------
    async def async_start(self, door_id: str, until: datetime) -> None:
        """Turn auto-lock off, unlock once, lock again at `until` (UTC).

        Pressed again while held: only the end time changes (no new unlock).
        """
        now = dt_util.utcnow()
        if until - now < MIN_AHEAD or until - now > MAX_AHEAD:
            raise invalid("hold_time")
        door = (self.coordinator.data or {}).get(door_id)
        if door is None:
            raise invalid("choose_lock")
        if door.has_gateway is False:
            raise invalid("hold_no_gateway")
        async with self._lock(door_id):
            existing = self._holds.get(door_id)
            if existing is not None and existing.get("phase") == ACTIVE:
                existing["until"] = until.isoformat()
                await self._save()
                self._hold_state(door_id, until)
                self._schedule(door_id, until)
                self.coordinator.async_update_listeners()
                return
            if existing is not None:
                # Still putting auto-lock back from an earlier hold.
                raise invalid("hold_busy")
            restore = door.auto_lock_seconds
            if restore is None:
                raise invalid("hold_auto_lock_unknown")
            self._gen += 1
            hold: dict[str, Any] = {"phase": PREPARING, "until": until.isoformat(), "restore": restore, "gen": self._gen}
            # Saved BEFORE auto-lock changes: a restart can always put it back.
            self._holds[door_id] = hold
            await self._save()
            try:
                await self._start_locked(door_id, door, hold, restore, until)
            except BaseException as err:
                # Whatever stopped the start (error, cancel): the plan must
                # still end. Never unlock again; lock at the time if it may
                # be open, else only put auto-lock back.
                if not isinstance(err, (WeAccessError, HomeAssistantError, asyncio.CancelledError)):
                    _LOGGER.exception("WeAccess: keep unlocked on %s failed to start", door_id)
                if door_id in self._holds and door_id not in self._timers:
                    if hold.get("phase") == ACTIVE:
                        self._schedule(door_id, until)
                    else:
                        hold["phase"] = RESTORING
                        self._schedule(door_id, dt_util.utcnow() + RECOVER_DELAY)
                raise
        self.coordinator.async_update_listeners()

    async def _start_locked(
        self, door_id: str, door: Any, hold: dict[str, Any], restore: int, until: datetime
    ) -> None:
        """The part of a start that changes the lock. Caller holds the mutex."""
        if restore:
            try:
                await self.coordinator.api.set_auto_lock(door_id, 0)
            except WeAccessError as err:
                if err.not_sent:
                    self._holds.pop(door_id, None)
                    await self._save()
                else:
                    # Maybe changed: put it back (never unlock).
                    hold["phase"] = RESTORING
                    await self._save()
                    self._schedule(door_id, dt_util.utcnow() + RECOVER_DELAY)
                raise api_error("auto_lock", err) from err
            door.auto_lock_seconds = 0
        hold["phase"] = ACTIVE
        self._schedule(door_id, until)
        await self._save()
        try:
            await self.coordinator.api.command(door_id, "unlock")
        except WeAccessError as err:
            if err.not_sent or (err.key is not None and not err.transient):
                # Nothing was opened: put auto-lock back and stop.
                hold["phase"] = RESTORING
                await self._save()
                await self._restore(door_id)
            else:
                # The door may be open: keep the plan, it locks at the time.
                hold["unlocked_mono"] = asyncio.get_running_loop().time()
                self._hold_state(door_id, until, "unknown")
                self.coordinator.async_update_listeners()
            raise api_error("unlock", err) from err
        hold["unlocked_mono"] = asyncio.get_running_loop().time()
        self._hold_state(door_id, until)

    # ---- end ----------------------------------------------------------------
    @callback
    def async_lock_done(self, door_id: str, sent_at: float) -> None:
        """The lock entity locked the door (command sent at loop time sent_at)."""
        self._track(self.async_locked(door_id, sent_at))

    async def async_locked(self, door_id: str, sent_at: float) -> None:
        """A lock went through from the lock entity: the hold is over, unless
        that lock was sent before this hold's unlock (then the unlock came
        after it and the door is open again)."""
        async with self._lock(door_id):
            hold = self._holds.get(door_id)
            if hold is None or hold.get("phase") != ACTIVE:
                return
            unlocked = hold.get("unlocked_mono")
            if unlocked is None or sent_at < unlocked:
                return
            hold["phase"] = RESTORING
            await self._save()
            self.coordinator.lock_state_hold.pop(door_id, None)
            await self._restore(door_id)

    async def _run(self, door_id: str, gen: int) -> None:
        """Timer: lock at the end time (active) or finish putting auto-lock back."""
        try:
            async with self._lock(door_id):
                hold = self._holds.get(door_id)
                if hold is None or hold.get("gen") != gen:
                    return
                if hold.get("phase") == ACTIVE:
                    locked = await self._lock_door(door_id)
                    hold["phase"] = RESTORING
                    await self._save()
                    if not locked:
                        until = dt_util.parse_datetime(str(hold.get("until")))
                        self._notify(
                            door_id,
                            "not_locked",
                            time=dt_util.as_local(until).strftime("%H:%M") if until else "?",
                        )
                await self._restore(door_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("WeAccess: keep unlocked on %s failed", door_id)
            self._notify(door_id, "failed")
            if door_id in self._holds:
                # Try again later (locking and auto-lock only, never an unlock).
                self._schedule(door_id, dt_util.utcnow() + RETRY_AFTER_ERROR)

    async def _lock_door(self, door_id: str) -> bool:
        """Lock, a few tries (locking is safe to repeat; unlocking never is)."""
        for attempt in range(LOCK_ATTEMPTS):
            try:
                await self.coordinator.api.command(door_id, "lock")
            except WeAccessAuthError:
                return False
            except WeAccessError as err:
                _LOGGER.warning("WeAccess: locking %s at the end of the hold failed (%s)", door_id, err)
                if attempt + 1 < LOCK_ATTEMPTS:
                    await asyncio.sleep(LOCK_RETRY_SECONDS)
                continue
            self.coordinator.lock_state_hold.pop(door_id, None)
            self.coordinator.api.refresh_status_soon(door_id)
            self.hass.async_create_task(self.coordinator.async_request_refresh())
            return True
        return False

    async def _restore(self, door_id: str) -> None:
        """Put auto-lock back (phase restoring). Caller holds the door's mutex.
        The plan is removed only once that worked; else it is kept for the
        next start of Home Assistant."""
        hold = self._holds.get(door_id)
        if hold is None:
            return
        restore = hold.get("restore")
        if restore:
            for attempt in range(RESTORE_ATTEMPTS):
                try:
                    await self.coordinator.api.set_auto_lock(door_id, int(restore))
                    break
                except WeAccessError as err:
                    _LOGGER.warning("WeAccess: setting auto-lock back on %s failed (%s)", door_id, err)
                    if attempt + 1 < RESTORE_ATTEMPTS and not isinstance(err, WeAccessAuthError):
                        await asyncio.sleep(RESTORE_RETRY_SECONDS)
                        continue
                    self._notify(door_id, "not_restored", seconds=str(restore))
                    self.coordinator.async_update_listeners()
                    return
            door = (self.coordinator.data or {}).get(door_id)
            if door is not None:
                door.auto_lock_seconds = int(restore)
        await self._save(without=door_id)
        self._holds.pop(door_id, None)
        self._cancel_timer(door_id)
        self.coordinator.async_update_listeners()

    # ---- helpers ------------------------------------------------------------
    def _lock(self, door_id: str) -> asyncio.Lock:
        return self._mutex.setdefault(door_id, asyncio.Lock())

    async def _save(self, without: str | None = None) -> None:
        await self._store.async_save(
            {
                d: {k: v for k, v in h.items() if k in ("phase", "until", "restore")}
                for d, h in self._holds.items()
                if d != without
            }
        )
        for update in list(self._listeners):
            update()

    def _schedule(self, door_id: str, when: datetime) -> None:
        self._cancel_timer(door_id)
        hold = self._holds.get(door_id)
        if hold is None:
            return
        # New generation each time: an older timer that already fired and is
        # waiting for the door can no longer act on the new plan.
        self._gen += 1
        gen = hold["gen"] = self._gen

        @callback
        def fire(_now: datetime) -> None:
            self._timers.pop(door_id, None)
            self._track(self._run(door_id, gen))

        self._timers[door_id] = async_track_point_in_utc_time(self.hass, fire, when)

    def _track(self, coro: Coroutine[Any, Any, None]) -> None:
        task = self.hass.async_create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cancel_timer(self, door_id: str) -> None:
        cancel = self._timers.pop(door_id, None)
        if cancel is not None:
            cancel()

    def _hold_state(self, door_id: str, until: datetime, state: str = "unlocked") -> None:
        """Show the door as unlocked (or unknown) until the end time."""
        self.coordinator.lock_state_hold[door_id] = (until + STATE_SLACK, state)
        self.coordinator.api.forget_lock_state(door_id)
        door = (self.coordinator.data or {}).get(door_id)
        if door is not None:
            door.lock_state = state

    def _notify(self, door_id: str, key: str, **values: str) -> None:
        door = (self.coordinator.data or {}).get(door_id)
        name = door.name if door is not None and door.name else door_id
        lang = (self.hass.config.language or "en").split("-")[0]
        texts = TEXTS.get(lang, TEXTS["en"])
        persistent_notification.async_create(
            self.hass,
            texts[key].format(door=name, **values),
            title=texts["title"].format(door=name),
            notification_id=f"{DOMAIN}_hold_{door_id}_{key}",
        )
