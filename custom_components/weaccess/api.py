"""Minimal WeAccess API client (prototype, partner API).

Talks only to the WeAccess API, never to the lock vendor. Phase 1 will
replace partner keys with OAuth2 and add a state endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from urllib.parse import quote
import time

import aiohttp


class WeAccessError(Exception):
    """Generic API error. transient: WeAccess, the gateway or the lock did not
    answer in time (worth trying again later), as opposed to a refusal."""

    def __init__(self, message: str, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class WeAccessAuthError(WeAccessError):
    """Credentials rejected."""


class WeAccessNotFoundError(WeAccessError):
    """Endpoint or object not found (e.g. an API feature not deployed yet)."""


@dataclass
class Door:
    door_id: str
    name: str
    zones: list[str] = field(default_factory=list)
    auto_lock_seconds: int | None = None
    passage_enabled: bool | None = None
    passage_windows: int = 0
    passage_window_list: list[dict[str, Any]] = field(default_factory=list)
    status_supported: bool = False
    battery_percent: int | None = None
    gateway_online: bool | None = None
    lock_state: str = "unknown"
    door_open: bool | None = None
    status_updated_at: str | None = None


@dataclass
class GuestDoor:
    door_id: str
    door_name: str
    on_lock: bool | None


@dataclass
class GuestAccess:
    visit_id: str
    name: str
    code_masked: str | None
    valid_from: str
    valid_to: str
    status: str
    doors: list[GuestDoor] = field(default_factory=list)


@dataclass
class PassageDay:
    date: str
    start_time: str
    end_time: str


@dataclass
class DoorEvent:
    event_id: str
    door_id: str
    at: str
    action: str
    method: str
    success: bool
    user_name: str | None
    # The guest access (visitId) behind a PIN, when the API knows it exactly.
    guest_id: str | None = None


# Asking a lock for its state goes over the gateway and wakes the lock, which
# costs battery. So the status (state, battery, gateway) is fetched at most
# this often per door, and right after a command from Home Assistant.
STATUS_INTERVAL_SECONDS = 15 * 60


class WeAccessApi:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        partner_key: str,
        api_key: str,
        site_id: str,
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._site = site_id
        self._headers = {
            "x-partner-key": partner_key,
            "x-api-key": api_key,
            "x-profile-id": site_id,
            "Accept": "application/json",
        }
        # door id -> (monotonic time of the last attempt, wall-clock ISO time of
        # the last successful fetch, last status body). A failed attempt counts
        # too, so an outage does not make every update wake the lock.
        self._status_cache: dict[str, tuple[float, str | None, dict[str, Any] | None]] = {}

    def refresh_status_soon(self, door_id: str) -> None:
        """Fetch this door's status on the next update (after a command)."""
        self._status_cache.pop(door_id, None)

    def forget_lock_state(self, door_id: str) -> None:
        """The door was unlocked after the last status; its state is unknown now."""
        cached = self._status_cache.get(door_id)
        if cached is not None and cached[2] is not None:
            body = dict(cached[2])
            body["lockState"] = "unknown"
            self._status_cache[door_id] = (cached[0], cached[1], body)

    def status_fetched_at(self, door_id: str) -> str | None:
        cached = self._status_cache.get(door_id)
        return cached[1] if cached else None

    async def _request(self, method: str, path: str, json: dict[str, Any] | None = None) -> Any:
        url = f"{self._base}/we-access/partner/{self._site}{path}"
        try:
            async with self._session.request(
                method, url, headers=self._headers, json=json, timeout=aiohttp.ClientTimeout(total=20)
            ) as resp:
                if resp.status in (401, 403):
                    raise WeAccessAuthError(f"HTTP {resp.status}")
                if resp.status == 404:
                    raise WeAccessNotFoundError("HTTP 404")
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if resp.status >= 400:
                    msg = data.get("error") if isinstance(data, dict) else None
                    raise WeAccessError(msg or f"HTTP {resp.status}", transient=resp.status in (429, 502, 503, 504))
                if data is None:
                    # 2xx without a body: the call went through; do not report
                    # a failure the user might "fix" by sending it again.
                    return {}
                if not isinstance(data, dict):
                    raise WeAccessError("Unexpected response from WeAccess")
                return data
        except (aiohttp.ClientError, TimeoutError) as err:
            raise WeAccessError(str(err) or "Request timed out", transient=True) from err

    @property
    def site_id(self) -> str:
        return self._site

    async def site_name(self) -> str:
        data = await self._request("GET", "/doors")
        return str(data.get("siteName") or self._site)

    async def doors(self) -> dict[str, Door]:
        data = await self._request("GET", "/doors")
        out: dict[str, Door] = {}
        for d in data.get("doors") or []:
            if not isinstance(d, dict) or not d.get("doorId"):
                continue
            door = Door(
                door_id=str(d["doorId"]),
                name=str(d.get("name") or d["doorId"]),
                zones=[str(z.get("zoneName", "")) for z in d.get("zones", [])],
            )
            await self._fill_auto_lock(door)
            await self._fill_passage(door)
            await self._fill_status(door)
            out[door.door_id] = door
        return out

    async def _optional(self, path: str) -> dict[str, Any] | None:
        """GET a per-door detail; None if it fails. Auth errors still raise."""
        try:
            return await self._request("GET", path)
        except WeAccessAuthError:
            raise
        except WeAccessError:
            return None

    async def _fill_auto_lock(self, door: Door) -> None:
        al = await self._optional(f"/door/{door.door_id}/auto-lock")
        if al is not None:
            door.auto_lock_seconds = al.get("autoLockSeconds")

    async def _fill_passage(self, door: Door) -> None:
        pm = await self._optional(f"/door/{door.door_id}/passage-mode")
        if pm is None:
            return
        mode = pm.get("mode") if isinstance(pm.get("mode"), dict) else {}
        door.passage_enabled = bool(mode.get("isEnabled")) if "isEnabled" in mode else None
        windows = pm.get("windows")
        door.passage_window_list = [w for w in windows if isinstance(w, dict)] if isinstance(windows, list) else []
        door.passage_windows = len(door.passage_window_list)

    async def _fill_status(self, door: Door) -> None:
        cached = self._status_cache.get(door.door_id)
        if cached is not None and time.monotonic() - cached[0] < STATUS_INTERVAL_SECONDS:
            st = cached[2]
        else:
            fetched_at = datetime.now(timezone.utc).isoformat()
            fresh = await self._optional(f"/door/{door.door_id}/status")
            if fresh is None:
                # Keep the last known values; try again after the interval.
                st = cached[2] if cached else None
                self._status_cache[door.door_id] = (time.monotonic(), cached[1] if cached else None, st)
            else:
                st = fresh
                self._status_cache[door.door_id] = (time.monotonic(), fetched_at, st)
        if st is None:
            return
        door.status_supported = True
        battery = st.get("batteryPercent")
        door.battery_percent = battery if isinstance(battery, int) else None
        gw = st.get("gatewayOnline")
        door.gateway_online = gw if isinstance(gw, bool) else None
        # Only "locked" is trusted. "unlocked" is often the cloud's echo of the
        # last unlock, also after the door locked itself again, so it is shown
        # as unknown (same rule as the WeAccess app).
        door.lock_state = "locked" if st.get("lockState") == "locked" else "unknown"
        open_ = st.get("doorOpen")
        door.door_open = open_ if isinstance(open_, bool) else None
        door.status_updated_at = st.get("updatedAt")

    async def events_since(
        self, since: str | None, after_id: str | None = None
    ) -> tuple[list[DoorEvent], str | None, str | None, bool]:
        """Door events oldest first: at or after since, or strictly after
        (since, after_id) when continuing a page.

        Returns (events, latest_at, last_event_id, has_more). latest_at is
        None when nothing moved the cursor (no events, or the API does not
        offer events yet), so the caller keeps its own cursor.
        """
        limit = 100
        path = f"/events?limit={limit}"
        if since:
            path += f"&since={quote(since)}"
            if after_id:
                path += f"&afterId={quote(after_id)}"
        try:
            data = await self._request("GET", path)
        except WeAccessAuthError:
            raise
        except WeAccessNotFoundError:
            return [], None, None, False
        out: list[DoorEvent] = []
        for e in data.get("events") or []:
            if not isinstance(e, dict) or not e.get("eventId") or not e.get("doorId"):
                continue
            out.append(
                DoorEvent(
                    event_id=str(e["eventId"]),
                    door_id=str(e["doorId"]),
                    at=str(e.get("at") or ""),
                    action=str(e.get("action") or "other"),
                    method=str(e.get("method") or "other"),
                    success=bool(e.get("success", True)),
                    user_name=e.get("userName") if isinstance(e.get("userName"), str) else None,
                    guest_id=str(e["guestId"]) if e.get("guestId") else None,
                )
            )
        latest = data.get("latestAt")
        last_id = data.get("lastEventId")
        return (
            out,
            latest if isinstance(latest, str) and latest else None,
            str(last_id) if last_id else None,
            bool(data.get("hasMore")),
        )

    async def add_passage_window(self, door_id: str, window: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/door/{door_id}/passage-mode/windows", json=window)

    async def delete_passage_window(self, door_id: str, window_id: int) -> None:
        await self._request("DELETE", f"/door/{door_id}/passage-mode/windows/{int(window_id)}")

    async def guest_accesses(self, include_ended: bool = False) -> list[GuestAccess] | None:
        """Guest accesses on the site; None if the API does not offer the list yet."""
        path = f"/visits?limit=200&includeEnded={'true' if include_ended else 'false'}"
        try:
            data = await self._request("GET", path)
        except WeAccessAuthError:
            raise
        except WeAccessNotFoundError:
            return None
        out: list[GuestAccess] = []
        for v in data.get("visits") or []:
            if not isinstance(v, dict) or not v.get("visitId"):
                continue
            doors = [
                GuestDoor(
                    door_id=str(d.get("doorId")),
                    door_name=str(d.get("doorName") or d.get("doorId")),
                    on_lock=d.get("onLock") if isinstance(d.get("onLock"), bool) else None,
                )
                for d in v.get("doors") or []
                if isinstance(d, dict) and d.get("doorId")
            ]
            out.append(
                GuestAccess(
                    visit_id=str(v["visitId"]),
                    name=str(v.get("name") or ""),
                    code_masked=v.get("codeMasked") if isinstance(v.get("codeMasked"), str) else None,
                    valid_from=str(v.get("validFrom") or ""),
                    valid_to=str(v.get("validTo") or ""),
                    status=str(v.get("status") or "unknown"),
                    doors=doors,
                )
            )
        return out

    async def passage_days(self, door_id: str, date_from: str, date_to: str) -> tuple[str | None, list[PassageDay]]:
        """Open passage days (local times) for a door, with the schedule's time zone."""
        data = await self._request(
            "GET", f"/door/{door_id}/passage-mode/schedule?from={quote(date_from)}&to={quote(date_to)}"
        )
        days: list[PassageDay] = []
        for d in data.get("days") or []:
            if isinstance(d, dict) and d.get("isOpen") and d.get("startTime") and d.get("endTime"):
                days.append(PassageDay(str(d.get("date")), str(d["startTime"]), str(d["endTime"])))
        tz = data.get("timeZone")
        return (tz if isinstance(tz, str) else None), days

    async def set_passage(self, door_id: str, enabled: bool) -> None:
        await self._request("PATCH", f"/door/{door_id}/passage-mode", json={"isEnabled": enabled})

    async def create_guest_access(
        self, name: str, door_ids: list[str], valid_from: str, valid_to: str, code: str | None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name,
            "validFrom": valid_from,
            "validTo": valid_to,
            "unlocks": [{"id": d, "type": "Door"} for d in door_ids],
        }
        if code:
            body["code"] = code
        return await self._request("POST", "/visit", json=body)

    async def delete_guest_access(self, visit_id: str) -> None:
        await self._request("DELETE", f"/visit/{quote(visit_id, safe="")}")

    async def command(self, door_id: str, action: str) -> None:
        """Queue lock/unlock. Raises if nothing was queued (never retried here)."""
        data = await self._request("POST", f"/door/{door_id}/{action}")
        if not data.get("accepted"):
            raise WeAccessError(f"{action} was not accepted")

    async def set_auto_lock(self, door_id: str, seconds: int) -> None:
        await self._request("PUT", f"/door/{door_id}/auto-lock", json={"seconds": seconds})
