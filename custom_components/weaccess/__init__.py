"""WeAccess integration for Home Assistant (prototype)."""

from __future__ import annotations

from datetime import datetime, time, timedelta, tzinfo
import json
import logging
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import (
    config_entry_oauth2_flow,
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .blueprint_install import install_blueprints
from .api import Door, DoorEvent, GuestAccess, PassageDay, WeAccessApi, WeAccessAuthError, WeAccessError
from .errors import api_error, invalid
from .hold import UnlockHoldManager, next_occurrence
from .oauth import async_ensure_implementation
from .config_flow import code_matches
from .const import (
    OPT_REQUIRE_CODE,
    AUTH_ACCOUNT,
    CONF_ACCOUNT_ID,
    CONF_AUTH_MODE,
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_PARTNER_KEY,
    CONF_SITE_ID,
    OAUTH_CLIENT_ID,
    OAUTH_REVOKE_URL,
    DEFAULT_BASE_URL,
    DOMAIN,
    EVENT_GUEST_ARRIVED,
    SCAN_INTERVAL_SECONDS,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.EVENT,
    Platform.LOCK,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_CREATE_GUEST = "create_guest_access"
SERVICE_DELETE_GUEST = "delete_guest_access"
SERVICE_ADD_PASSAGE = "add_passage_time"
SERVICE_REMOVE_PASSAGE = "remove_passage_time"
SERVICE_KEEP_UNLOCKED = "keep_unlocked_until"
WEEKDAY_NUMBERS = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}
EVENT_BUS_TYPE = f"{DOMAIN}_event"
EVENT_OVERLAP = timedelta(hours=1)
PASSAGE_SOON_REFRESH = timedelta(minutes=30)
ARRIVAL_SLACK = timedelta(minutes=5)
ARRIVED_KEEP = timedelta(days=60)


async def async_zone(tz_name: str | None) -> tzinfo:
    """A door's time zone (from the API) without blocking the event loop.

    The first lookup of a name reads the zone database from disk, so it
    goes through Home Assistant's executor-backed helper. Unknown or
    missing names fall back to Home Assistant's own time zone.
    """
    if tz_name:
        try:
            zone = await dt_util.async_get_time_zone(tz_name)
        except (ValueError, OSError):
            zone = None
        if zone is not None:
            return zone
    return dt_util.get_default_time_zone()


def _aware(value: str) -> datetime | None:
    """API instant; naive values are UTC."""
    try:
        parsed = dt_util.parse_datetime(value)
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_util.UTC)


class WeAccessCoordinator(DataUpdateCoordinator[dict[str, Door]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: WeAccessApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="WeAccess",
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.api = api
        # Event cursor (server time, inclusive). After a caught-up poll the
        # next one re-reads EVENT_OVERLAP before it, because a lock that was
        # offline uploads old events late; ids already seen are dropped.
        # While paging through a full page it continues exactly from the
        # cursor so it always moves forward. Until the first catch-up is done
        # (_seeding) ids are only recorded, so history is not replayed into
        # automations. Seen ids are kept by event time for the whole window
        # that can be re-read, so an overlap re-read never fires twice.
        self._events_cursor: str | None = None
        self._events_last_id: str | None = None
        self._events_paging = False
        self._seeding = True
        self._seen_event_ids: dict[str, datetime] = {}
        self.new_events: list[DoorEvent] = []
        # Doors unlocked from Home Assistant: until this time the cloud's
        # "locked" is stale, so this state (unlocked or unknown) is shown.
        self.lock_state_hold: dict[str, tuple[datetime, str]] = {}
        # "Hold unlocked until" (set in async_setup_entry).
        self.unlock_hold: UnlockHoldManager
        # Chosen end time per door (the "Keep unlocked until" time entity).
        self.keep_unlocked_time: dict[str, time] = {}
        # Door sensor (magnet) per door from its open/closed events: (open, at).
        # Only doors whose lock has a sensor ever get an entry.
        self.door_contact: dict[str, tuple[bool, datetime, int]] = {}
        # None = the API has no guest list yet.
        self.guests: list[GuestAccess] | None = None
        self.site_id = api.site_id
        # Passage days for today and tomorrow per door (for the calendar's
        # current/next event), refreshed at most every PASSAGE_SOON_REFRESH.
        self.passage_soon: dict[str, tuple[tzinfo, list[PassageDay]]] = {}
        self._passage_soon_at: datetime | None = None
        self._passage_soon_key: tuple[tuple[str, str, bool | None], ...] = ()
        # Guest accesses whose code has opened a door (EVENT_GUEST_ARRIVED
        # fires once per guest), kept across restarts: visit id -> valid_to.
        self._arrived_store: Store[dict[str, str]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.arrived")
        self._arrived: dict[str, str] = {}

    def diagnostics_events(self) -> dict[str, Any]:
        return {
            "cursor": self._events_cursor,
            "paging": self._events_paging,
            "seeding": self._seeding,
            "seen_ids": len(self._seen_event_ids),
            "guests_arrived": len(self._arrived),
        }

    async def async_load_arrived(self) -> None:
        data = await self._arrived_store.async_load()
        self._arrived = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _forget_unlocked_states(self, events: list[DoorEvent], doors: dict[str, Door]) -> None:
        """A "locked" status older than an unlock event is no longer true."""
        for e in events:
            if not (e.success and e.action == "unlock") or e.door_id not in doors:
                continue
            fetched = _aware(self.api.status_fetched_at(e.door_id) or "")
            at = _aware(e.at)
            if fetched is not None and at is not None and at > fetched:
                self.api.forget_lock_state(e.door_id)
                doors[e.door_id].lock_state = "unknown"

    def _match_guest(self, e: DoorEvent) -> GuestAccess | None:
        """The guest access behind a code unlock, or None when not certain.

        Exact when the API sends guestId. Older APIs only send the code
        user's name, then the match is name + door + validity, and a
        non-unique match (two guests with the same name) claims nothing.
        """
        guests = self.guests or []
        if e.guest_id:
            return next((g for g in guests if g.visit_id == e.guest_id), None)
        at = _aware(e.at)
        if at is None or not e.user_name:
            return None
        name = e.user_name.strip().casefold()
        candidates = []
        for g in guests:
            start = _aware(g.valid_from)
            end = _aware(g.valid_to)
            if start is None or end is None or g.name.strip().casefold() != name:
                continue
            if g.doors and e.door_id not in {d.door_id for d in g.doors}:
                continue
            if start - ARRIVAL_SLACK <= at <= end + ARRIVAL_SLACK:
                candidates.append(g)
        if len(candidates) > 1:
            _LOGGER.debug("Code unlock by %s matches several guests; no arrival sent", e.user_name)
        return candidates[0] if len(candidates) == 1 else None

    def _guest_arrivals(self, events: list[DoorEvent], doors: dict[str, Door]) -> None:
        """Fire EVENT_GUEST_ARRIVED the first time a guest's code is used."""
        changed = False
        for e in events if self.guests else []:
            if not (e.success and e.action == "unlock" and e.method == "code"):
                continue
            match = self._match_guest(e)
            if match is None or match.visit_id in self._arrived:
                continue
            self._arrived[match.visit_id] = match.valid_to
            changed = True
            self.hass.bus.async_fire(
                EVENT_GUEST_ARRIVED,
                {
                    "guest_id": match.visit_id,
                    "name": match.name,
                    "door_id": e.door_id,
                    "door_name": doors[e.door_id].name if e.door_id in doors else e.door_id,
                    "valid_from": match.valid_from,
                    "valid_to": match.valid_to,
                    "at": e.at,
                },
            )
        # Forget a guest only well after its access ended, so a re-read event
        # can never announce it twice.
        horizon = dt_util.utcnow() - ARRIVED_KEEP
        expired = [k for k, v in self._arrived.items() if (end := _aware(v)) is not None and end < horizon]
        for k in expired:
            del self._arrived[k]
        if changed or expired:
            self._arrived_store.async_delay_save(lambda: dict(self._arrived), 5)

    async def _refresh_guests(self) -> None:
        try:
            # Ended ones too (last 30 days), so overviews can show recent guests.
            self.guests = await self.api.guest_accesses(include_ended=True)
        except WeAccessAuthError:
            raise
        except WeAccessError as err:
            _LOGGER.debug("Guest list unavailable, keeping the last one: %s", err)

    async def _refresh_passage_soon(self, doors: dict[str, Door]) -> None:
        now = dt_util.utcnow()
        # Window contents, not just their count, so an edited time refreshes too.
        key = tuple(
            sorted(
                (d, json.dumps(door.passage_window_list, sort_keys=True, default=str), door.passage_enabled)
                for d, door in doors.items()
            )
        )
        if (
            self._passage_soon_at is not None
            and now - self._passage_soon_at < PASSAGE_SOON_REFRESH
            and key == self._passage_soon_key
        ):
            return
        today = dt_util.now().date()
        soon: dict[str, tuple[tzinfo, list[PassageDay]]] = {}
        for door_id, door in doors.items():
            if not door.passage_enabled or door.passage_windows == 0:
                continue
            try:
                tz_name, days = await self.api.passage_days(
                    door_id, (today - timedelta(days=1)).isoformat(), (today + timedelta(days=2)).isoformat()
                )
                soon[door_id] = (await async_zone(tz_name), days)
            except WeAccessAuthError:
                raise
            except WeAccessError as err:
                _LOGGER.debug("Passage schedule for %s unavailable: %s", door_id, err)
                if door_id in self.passage_soon:
                    soon[door_id] = self.passage_soon[door_id]
        self.passage_soon = soon
        self._passage_soon_at = now
        self._passage_soon_key = key

    def _door_contact_from(self, events: list[DoorEvent]) -> None:
        """Latest door-sensor event per door wins (re-reads change nothing)."""
        for e in events:
            if e.action not in ("doorOpened", "doorClosed"):
                continue
            at = _aware(e.at)
            if at is None:
                continue
            # Same second: the higher vendor id is the later record.
            order = (at, int(e.event_id) if e.event_id.isdigit() else 0)
            known = self.door_contact.get(e.door_id)
            if known is None or order > (known[1], known[2]):
                self.door_contact[e.door_id] = (e.action == "doorOpened", at, order[1])

    def _sync_device_names(self, doors: dict[str, Door]) -> None:
        """A lock renamed in the app or on weaccess.net gets its new name here too
        (unless renamed in Home Assistant). Entity ids stay, so automations keep working."""
        registry = dr.async_get(self.hass)
        for door_id, door in doors.items():
            device = registry.async_get_device(identifiers={(DOMAIN, door_id)})
            if device is not None and device.name_by_user is None and device.name != door.name:
                registry.async_update_device(device.id, name=door.name)

    def _events_request(self) -> tuple[str, str | None]:
        """(since, after_id) for the next events call."""
        if self._events_cursor is None:
            return (dt_util.utcnow() - EVENT_OVERLAP).isoformat(), None
        if self._events_paging and self._events_last_id:
            # Continue strictly after the last event of the full page.
            return self._events_cursor, self._events_last_id
        cursor = _aware(self._events_cursor)
        if cursor is None:
            return self._events_cursor, None
        return (cursor - EVENT_OVERLAP).isoformat(), None

    async def _async_update_data(self) -> dict[str, Door]:
        # Cleared first: listeners are also told about a FAILED update, and
        # must not handle the previous batch a second time.
        self.new_events = []
        events_ok = True
        try:
            doors = await self.api.doors()
            since, after_id = self._events_request()
            try:
                events, cursor, last_id, has_more = await self.api.events_since(since, after_id)
            except WeAccessAuthError:
                raise
            except WeAccessError as err:
                # Events are an extra: keep the locks available and the cursor
                # where it is; the next poll reads the same window again.
                _LOGGER.debug("Events unavailable, trying again next poll: %s", err)
                events, cursor, last_id, has_more = [], None, None, self._events_paging
                events_ok = False
            # Extras: a failure here must not take the locks offline.
            await self._refresh_guests()
            await self._refresh_passage_soon(doors)
        except WeAccessAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except WeAccessError as err:
            raise UpdateFailed(str(err)) from err
        self._sync_device_names(doors)
        held_now = dt_util.utcnow()
        for door_id, (until, held_state) in list(self.lock_state_hold.items()):
            if until <= held_now:
                del self.lock_state_hold[door_id]
            elif door_id in doors:
                doors[door_id].lock_state = held_state
        if not events_ok:
            return doors
        self._events_paging = has_more
        if cursor:
            self._events_cursor = cursor
            self._events_last_id = last_id
        elif self._events_cursor is None:
            self._events_cursor = dt_util.utcnow().isoformat()
        now = dt_util.utcnow()
        fresh = [e for e in events if e.event_id not in self._seen_event_ids]
        for e in fresh:
            self._seen_event_ids[e.event_id] = _aware(e.at) or now
        # Forget ids only once they are older than anything a re-read can return.
        cursor_dt = _aware(self._events_cursor or "") or now
        horizon = min(cursor_dt, now) - EVENT_OVERLAP * 2
        self._seen_event_ids = {k: v for k, v in self._seen_event_ids.items() if v >= horizon}
        if self._seeding:
            fresh = []
            if not has_more:
                self._seeding = False
        self.new_events = fresh
        for e in fresh:
            self.hass.bus.async_fire(
                EVENT_BUS_TYPE,
                {
                    "door_id": e.door_id,
                    "door_name": doors[e.door_id].name if e.door_id in doors else e.door_id,
                    "action": e.action,
                    "method": e.method,
                    "success": e.success,
                    "user_name": e.user_name,
                    "credential": e.credential,
                    "credential_hint": e.credential_hint,
                    "guest_id": e.guest_id,
                    "at": e.at,
                },
            )
        self._door_contact_from(events)
        self._forget_unlocked_states(events, doors)
        self._guest_arrivals(fresh, doors)
        return doors


type WeAccessConfigEntry = ConfigEntry[WeAccessCoordinator]


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt_util.get_default_time_zone())
    return dt_util.as_utc(value)


def _resolve_doors(hass: HomeAssistant, entity_ids: list[str]) -> tuple[WeAccessConfigEntry, list[str]]:
    """Map WeAccess lock entities to (config entry, door ids). One site per call."""
    registry = er.async_get(hass)
    entry: WeAccessConfigEntry | None = None
    door_ids: list[str] = []
    for entity_id in entity_ids:
        reg = registry.async_get(entity_id)
        if reg is None or reg.platform != DOMAIN or not reg.unique_id.endswith("_lock"):
            raise invalid("not_weaccess_lock", entity_id=entity_id)
        this_entry = hass.config_entries.async_get_entry(reg.config_entry_id or "")
        if this_entry is None or this_entry.state is not ConfigEntryState.LOADED:
            raise invalid("not_loaded", entity_id=entity_id)
        if this_entry.data.get(CONF_AUTH_MODE) == AUTH_ACCOUNT:
            # Guest accesses and passage times are not offered for app accounts yet.
            raise invalid("account_not_supported")
        if entry is not None and entry.entry_id != this_entry.entry_id:
            raise invalid("same_site")
        entry = this_entry
        door_ids.append(reg.unique_id.removesuffix("_lock"))
    if entry is None:
        raise invalid("choose_lock")
    return entry, door_ids


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    # Built-in sign-in with a WeAccess app account (no credentials to enter).
    await async_ensure_implementation(hass)
    store: Store[dict[str, str]] = Store(hass, 1, f"{DOMAIN}.blueprints")
    try:
        loaded = await store.async_load()
        installed = {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}
        record = await hass.async_add_executor_job(
            install_blueprints,
            Path(__file__).parent / "blueprints",
            Path(hass.config.path("blueprints")),
            installed,
        )
        if record != installed:
            await store.async_save(record)
    except OSError as err:
        _LOGGER.warning("Could not install the WeAccess blueprints: %s", err)

    async def create_guest(call: ServiceCall) -> ServiceResponse:
        entry, door_ids = _resolve_doors(hass, call.data[ATTR_ENTITY_ID])
        valid_from = _to_utc(call.data["valid_from"])
        valid_to = _to_utc(call.data["valid_to"])
        if valid_to <= valid_from:
            raise invalid("end_after_start")
        try:
            res = await entry.runtime_data.api.create_guest_access(
                call.data["name"],
                door_ids,
                valid_from.isoformat(),
                valid_to.isoformat(),
                call.data.get("code"),
            )
        except WeAccessError as err:
            raise api_error("guest_create", err) from err
        await entry.runtime_data.async_request_refresh()
        # The PIN is never returned: whoever calls this already chose it.
        return {
            "guest_id": res.get("visitId"),
            "valid_from": res.get("validFrom"),
            "valid_to": res.get("validTo"),
        }

    async def delete_guest(call: ServiceCall) -> None:
        entry, _ = _resolve_doors(hass, call.data[ATTR_ENTITY_ID])
        try:
            await entry.runtime_data.api.delete_guest_access(call.data["guest_id"])
        except WeAccessError as err:
            raise api_error("guest_delete", err) from err
        await entry.runtime_data.async_request_refresh()

    async def add_passage(call: ServiceCall) -> ServiceResponse:
        entry, door_ids = _resolve_doors(hass, call.data[ATTR_ENTITY_ID])
        if any(t.second or t.microsecond for t in (call.data["start_time"], call.data["end_time"])):
            raise invalid("whole_minutes")
        start: str = call.data["start_time"].strftime("%H:%M")
        end: str = call.data["end_time"].strftime("%H:%M")
        if end <= start:
            raise invalid("end_after_start")
        day = call.data.get("date")
        weekdays: list[str] = call.data.get("weekdays") or []
        if (day is None) == (not weekdays):
            raise invalid("weekdays_or_date")
        if day is not None:
            windows = [{"action": "INCLUDE", "patternType": "ONE_DAY", "startDate": day.isoformat(),
                        "startTime": start, "endTime": end}]
        else:
            windows = [{"action": "INCLUDE", "patternType": "WEEKLY", "weekday": WEEKDAY_NUMBERS[d],
                        "runEveryWeeks": 1, "startTime": start, "endTime": end} for d in weekdays]
        api = entry.runtime_data.api
        created: list[dict[str, Any]] = []
        try:
            for door_id in door_ids:
                for w in windows:
                    res = await api.add_passage_window(door_id, w)
                    win = res.get("window") if isinstance(res.get("window"), dict) else res
                    created.append({"lock": door_id, "time_id": win.get("id")})
        except WeAccessError as err:
            # Earlier times are already active on their locks. Say exactly
            # which, so they can be removed or kept instead of re-created.
            done = ", ".join(f"#{c['time_id']} ({c['lock']})" for c in created) or "-"
            raise api_error("passage_add", err, created=done) from err
        finally:
            await entry.runtime_data.async_request_refresh()
        return {"created": created}

    async def remove_passage(call: ServiceCall) -> None:
        entry, door_ids = _resolve_doors(hass, call.data[ATTR_ENTITY_ID])
        if len(door_ids) != 1:
            raise invalid("one_lock")
        door = (entry.runtime_data.data or {}).get(door_ids[0])
        window = next(
            (w for w in (door.passage_window_list if door else []) if w.get("id") == call.data["time_id"]),
            None,
        )
        if window is None:
            raise invalid("no_passage_time", time_id=str(call.data["time_id"]))
        if window.get("action") == "EXCLUDE":
            # Removing a closed day can open the door on that day; keep that
            # decision on weaccess.net where the whole schedule is visible.
            raise invalid("closed_days_web")
        try:
            await entry.runtime_data.api.delete_passage_window(door_ids[0], call.data["time_id"])
        except WeAccessError as err:
            raise api_error("passage_remove", err) from err
        finally:
            await entry.runtime_data.async_request_refresh()

    # Who can open the doors: administrators only.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_ADD_PASSAGE,
        add_passage,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Optional("weekdays"): vol.All(cv.ensure_list, [vol.In(list(WEEKDAY_NUMBERS))]),
                vol.Optional("date"): cv.date,
                vol.Required("start_time"): cv.time,
                vol.Required("end_time"): cv.time,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    async def keep_unlocked(call: ServiceCall) -> None:
        registry = er.async_get(hass)
        entity_ids: list[str] = call.data[ATTR_ENTITY_ID]
        if len(entity_ids) != 1:
            raise invalid("one_lock")
        reg = registry.async_get(entity_ids[0])
        if reg is None or reg.platform != DOMAIN or not reg.unique_id.endswith("_lock"):
            raise invalid("not_weaccess_lock", entity_id=entity_ids[0])
        entry = hass.config_entries.async_get_entry(reg.config_entry_id or "")
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            raise invalid("not_loaded", entity_id=entity_ids[0])
        code = call.data.get("code")
        if entry.options.get(OPT_REQUIRE_CODE) and not await hass.async_add_executor_job(
            code_matches, code, dict(entry.options)
        ):
            raise invalid("wrong_code")
        until = next_occurrence(call.data["until"], dt_util.utcnow())
        await entry.runtime_data.unlock_hold.async_start(reg.unique_id.removesuffix("_lock"), until)

    hass.services.async_register(
        DOMAIN,
        SERVICE_KEEP_UNLOCKED,
        keep_unlocked,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Required("until"): cv.time,
                vol.Optional("code"): cv.string,
            }
        ),
    )
    # Who can open the doors: administrators only.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_REMOVE_PASSAGE,
        remove_passage,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Required("time_id"): vol.Coerce(int),
            }
        ),
    )
    # Who can open the doors: administrators only.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_CREATE_GUEST,
        create_guest,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Required("name"): vol.All(cv.string, vol.Length(min=1, max=255)),
                vol.Required("valid_from"): cv.datetime,
                vol.Required("valid_to"): cv.datetime,
                vol.Optional("code"): vol.All(cv.string, vol.Match(r"^[1-9][0-9]{3,8}$")),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    # Who can open the doors: administrators only.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_DELETE_GUEST,
        delete_guest,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Required("guest_id"): cv.string,
            }
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: WeAccessConfigEntry) -> bool:
    if entry.data.get(CONF_AUTH_MODE) == AUTH_ACCOUNT:
        implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(hass, entry)
        api = WeAccessApi(
            async_get_clientsession(hass),
            DEFAULT_BASE_URL,
            site_id=f"account_{entry.data[CONF_ACCOUNT_ID]}",
            oauth=config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation),
        )
    else:
        api = WeAccessApi(
            async_get_clientsession(hass),
            entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
            entry.data[CONF_PARTNER_KEY],
            entry.data[CONF_API_KEY],
            entry.data[CONF_SITE_ID],
        )
    coordinator = WeAccessCoordinator(hass, entry, api)
    coordinator.unlock_hold = UnlockHoldManager(hass, coordinator, entry.entry_id)
    await coordinator.async_load_arrived()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # Saved "keep unlocked" plans: read before the lock entities exist, so a
    # lock pressed right after start still ends its hold.
    await coordinator.unlock_hold.async_load()
    entry.async_on_unload(coordinator.unlock_hold.async_unload)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    options_seen = dict(entry.options)

    async def _async_entry_updated(hass: HomeAssistant, entry: WeAccessConfigEntry) -> None:
        # Also called each time the sign-in token is renewed (entry.data):
        # reload only when the options themselves changed.
        nonlocal options_seen
        if dict(entry.options) == options_seen:
            return
        options_seen = dict(entry.options)
        await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_remove_entry(hass: HomeAssistant, entry: WeAccessConfigEntry) -> None:
    """Removed in Home Assistant: end the connection at WeAccess too."""
    if entry.data.get(CONF_AUTH_MODE) != AUTH_ACCOUNT:
        return
    token = (entry.data.get("token") or {}).get("refresh_token")
    if not token:
        return
    try:
        async with async_get_clientsession(hass).post(
            OAUTH_REVOKE_URL,
            data={"token": token, "client_id": OAUTH_CLIENT_ID},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status >= 400:
                _LOGGER.debug("WeAccess revoke answered HTTP %s", resp.status)
    except (aiohttp.ClientError, TimeoutError) as err:
        # Best effort: it can also be removed on weaccess.net/connect.
        _LOGGER.debug("WeAccess revoke failed: %s", err)


async def async_unload_entry(hass: HomeAssistant, entry: WeAccessConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
