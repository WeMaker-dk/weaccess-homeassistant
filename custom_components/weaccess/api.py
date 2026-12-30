"""WeAccess API client.

Two ways in, same entities:
  * partner: a business site, signed in with partner key + API key
    (/we-access/partner/{site}/...)
  * account: a WeAccess app account, signed in with OAuth2
    (/we-access/integration/v1/...). Only the account's own locks; no
    guest accesses or passage schedules yet.

Talks only to the WeAccess API, never to the lock vendor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from urllib.parse import quote
import re
import time

import aiohttp

try:  # Home Assistant 2025.x+: token refresh failures are mapped.
    from homeassistant.exceptions import OAuth2TokenRequestReauthError
except ImportError:  # pragma: no cover - older Home Assistant
    class OAuth2TokenRequestReauthError(Exception):  # type: ignore[no-redef]
        """Placeholder; never raised."""

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session


# 403 texts that mean the partner keys or site are refused (a door-level 403,
# e.g. a shared door, is an ordinary error and must not ask for new keys).
# The kinds the API sends in "credential"; anything else is dropped, so
# no other value (such as a code) can reach entity attributes.
CREDENTIAL_KINDS = frozenset({"pin", "card", "fingerprint", "wristband", "face", "palm"})
_DIGIT_RUN = re.compile(r"\d{4,}")


def _scrub(text: str) -> str:
    """Server error text without long digit runs (it could echo a PIN)."""
    return _DIGIT_RUN.sub("****", text)


PARTNER_KEY_REFUSALS = frozenset(
    {
        "siteId is not enabled for this partner",
        "No enabled profiles exist for this partner",
        "profileId is not enabled for this partner",
    }
)


class WeAccessError(Exception):
    """Generic API error. transient: WeAccess, the gateway or the lock did not
    answer in time (worth trying again later), as opposed to a refusal."""

    def __init__(
        self, message: str, transient: bool = False, not_sent: bool = False, key: str | None = None
    ) -> None:
        super().__init__(message)
        self.transient = transient
        # Known NOT to have reached the lock (it was busy): safe to try again.
        self.not_sent = not_sent
        # A known cause with its own translated text (strings.json "exceptions").
        self.key = key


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
    # False only when WeAccess says the lock has no gateway (cannot be reached).
    has_gateway: bool | None = None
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
    # App account: kind of credential (pin, card, fingerprint, ...). No part
    # of a code is ever exposed.
    credential: str | None = None


# Asking a lock for its state goes over the gateway and wakes the lock, which
# costs battery. So the status (state, battery, gateway) is fetched at most
# this often per door, and right after a command from Home Assistant.
STATUS_INTERVAL_SECONDS = 15 * 60

# How long Home Assistant waits for a lock/unlock answer (account sign-in).
COMMAND_TIMEOUT_SECONDS = 60


class WeAccessApi:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        partner_key: str = "",
        api_key: str = "",
        site_id: str = "",
        oauth: OAuth2Session | None = None,
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._site = site_id
        self._oauth = oauth
        self._headers = (
            {"Accept": "application/json"}
            if oauth is not None
            else {
                "x-partner-key": partner_key,
                "x-api-key": api_key,
                "x-profile-id": site_id,
                "Accept": "application/json",
            }
        )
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

    @property
    def account_mode(self) -> bool:
        """Signed in with a WeAccess app account (OAuth2)."""
        return self._oauth is not None

    async def _auth_headers(self) -> dict[str, str]:
        if self._oauth is None:
            return self._headers
        try:
            await self._oauth.async_ensure_token_valid()
        except (ConfigEntryAuthFailed, OAuth2TokenRequestReauthError) as err:
            # The sign-in was revoked or has expired: ask for a new one.
            raise WeAccessAuthError("Sign-in no longer valid") from err
        except aiohttp.ClientResponseError as err:
            # Older Home Assistant: the raw token-endpoint answer. WeAccess
            # answers a refresh with 400 only for invalid_grant (revoked,
            # expired, reused) and 401 for an unknown client; limits are 429.
            if err.status in (400, 401):
                raise WeAccessAuthError("Sign-in no longer valid") from err
            raise WeAccessError("Could not renew the sign-in", transient=True) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise WeAccessError("Could not renew the sign-in", transient=True) from err
        except Exception as err:  # noqa: BLE001 - other token errors: try again later, keep the sign-in
            raise WeAccessError("Could not renew the sign-in", transient=True) from err
        return {**self._headers, "Authorization": f"Bearer {self._oauth.token['access_token']}"}

    async def _request(
        self, method: str, path: str, json: dict[str, Any] | None = None, timeout: float = 20
    ) -> Any:
        if self._oauth is not None:
            url = f"{self._base}/we-access/integration/v1{path}"
        else:
            url = f"{self._base}/we-access/partner/{self._site}{path}"
        headers = await self._auth_headers()
        try:
            async with self._session.request(
                method, url, headers=headers, json=json, timeout=aiohttp.ClientTimeout(total=timeout)
            ) as resp:
                if resp.status == 401:
                    raise WeAccessAuthError(f"HTTP {resp.status}")
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                error_text = data.get("error") if isinstance(data, dict) else None
                if resp.status == 403 and self._oauth is None and isinstance(error_text, str) and error_text in PARTNER_KEY_REFUSALS:
                    # The keys themselves (not one door) are refused.
                    raise WeAccessAuthError(str(error_text))
                if resp.status == 404:
                    raise WeAccessNotFoundError(_scrub(str(error_text or "HTTP 404")))
                if resp.status >= 400:
                    msg = (data.get("error") or data.get("result")) if isinstance(data, dict) else None
                    raise WeAccessError(
                        _scrub(str(msg)) if msg else f"HTTP {resp.status}",
                        transient=resp.status in (429, 502, 503, 504),
                    )
                if data is None:
                    # 2xx without a body: the call went through; do not report
                    # a failure the user might "fix" by sending it again.
                    return {}
                if not isinstance(data, dict):
                    # Transient: after a command it may still have gone through.
                    raise WeAccessError("Unexpected response from WeAccess", transient=True)
                return data
        except (aiohttp.ClientError, TimeoutError) as err:
            raise WeAccessError(str(err) or "Request timed out", transient=True) from err

    @property
    def site_id(self) -> str:
        return self._site

    async def site_name(self) -> str:
        data = await self._request("GET", "/doors")
        return str(data.get("siteName") or self._site)

    async def account(self) -> tuple[str, str]:
        """(stable account id, e-mail) of the signed-in app account."""
        data = await self._request("GET", "/account")
        account_id = data.get("accountId")
        if not isinstance(account_id, str) or not account_id:
            raise WeAccessError("Unexpected response from WeAccess")
        email = data.get("email")
        return account_id, email if isinstance(email, str) else account_id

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
                has_gateway=d["hasGateway"] if isinstance(d.get("hasGateway"), bool) else None,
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
        if self.account_mode:
            return  # not offered for app accounts yet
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
                    credential=c if isinstance(c := e.get("credential"), str) and c in CREDENTIAL_KINDS else None,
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
        if self.account_mode:
            return None  # not offered for app accounts yet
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
                    valid_from=str(v.get("validFrom") or ""),
                    valid_to=str(v.get("validTo") or ""),
                    status=str(v.get("status") or "unknown"),
                    doors=doors,
                )
            )
        return out

    async def passage_days(self, door_id: str, date_from: str, date_to: str) -> tuple[str | None, list[PassageDay]]:
        """Open passage days (local times) for a door, with the schedule's time zone."""
        if self.account_mode:
            return None, []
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
        """Lock/unlock. Never retried here. Raises unless it went through.

        partner: the command is queued (accepted).
        account: one call through the gateway; the answer is confirmed,
        refused, busy or unknown. Unknown is transient: the door may have
        opened, so it must be checked before trying again.
        """
        try:
            # Account sign-in: WeAccess may wait for a busy gateway and ask once
            # more (up to ~50 s); giving up sooner would report "unknown".
            data = await self._request(
                "POST", f"/door/{door_id}/{action}", timeout=COMMAND_TIMEOUT_SECONDS if self.account_mode else 20
            )
        except WeAccessAuthError:
            raise
        except WeAccessError as err:
            if self.account_mode and str(err) == "busy":
                raise WeAccessError("The lock is busy", transient=True, not_sent=True) from err
            if self.account_mode and str(err) == "no_gateway":
                raise WeAccessError("The lock has no gateway", key="no_gateway") from err
            raise
        if not self.account_mode:
            accepted = data.get("accepted")
            if accepted is False:
                raise WeAccessError(f"{action} was not accepted")
            if accepted is not True:
                # 2xx without the field: it may well be queued. Never "failed",
                # which would invite pressing again.
                raise WeAccessError("No clear answer from WeAccess", transient=True)
            return
        result = data.get("result")
        if result == "confirmed":
            return
        if result == "refused":
            raise WeAccessError(f"{action} was refused by the lock", key=f"{action}_refused")
        if result == "busy":
            raise WeAccessError("The lock is busy", transient=True, not_sent=True)
        raise WeAccessError("No answer from the lock in time", transient=True)

    async def set_auto_lock(self, door_id: str, seconds: int) -> None:
        try:
            await self._request("PUT", f"/door/{door_id}/auto-lock", json={"seconds": seconds})
        except WeAccessAuthError:
            raise
        except WeAccessError as err:
            if self.account_mode and str(err) == "busy":
                raise WeAccessError("The lock is busy", transient=True, not_sent=True, key="auto_lock_not_sent") from err
            raise
