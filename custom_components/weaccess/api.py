"""Minimal WeAccess API client (prototype, partner API).

Talks only to the WeAccess API, never to the lock vendor. Phase 1 will
replace partner keys with OAuth2 and add a state endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import aiohttp


class WeAccessError(Exception):
    """Generic API error."""


class WeAccessAuthError(WeAccessError):
    """Credentials rejected."""


@dataclass
class Door:
    door_id: str
    name: str
    zones: list[str] = field(default_factory=list)
    auto_lock_seconds: int | None = None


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

    async def _request(self, method: str, path: str, json: dict[str, Any] | None = None) -> Any:
        url = f"{self._base}/we-access/partner/{self._site}{path}"
        try:
            async with self._session.request(
                method, url, headers=self._headers, json=json, timeout=aiohttp.ClientTimeout(total=20)
            ) as resp:
                if resp.status in (401, 403):
                    raise WeAccessAuthError(f"HTTP {resp.status}")
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if resp.status >= 400:
                    msg = data.get("error") if isinstance(data, dict) else None
                    raise WeAccessError(msg or f"HTTP {resp.status}")
                if not isinstance(data, dict):
                    raise WeAccessError("Unexpected response from WeAccess")
                return data
        except (aiohttp.ClientError, TimeoutError) as err:
            raise WeAccessError(str(err) or "Request timed out") from err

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
            try:
                al = await self._request("GET", f"/door/{door.door_id}/auto-lock")
                door.auto_lock_seconds = al.get("autoLockSeconds")
            except WeAccessAuthError:
                raise
            except WeAccessError:
                door.auto_lock_seconds = None
            out[door.door_id] = door
        return out

    async def command(self, door_id: str, action: str) -> None:
        """Queue lock/unlock. Raises if nothing was queued (never retried here)."""
        data = await self._request("POST", f"/door/{door_id}/{action}")
        if not data.get("accepted"):
            raise WeAccessError(f"{action} was not accepted")

    async def set_auto_lock(self, door_id: str, seconds: int) -> None:
        await self._request("PUT", f"/door/{door_id}/auto-lock", json={"seconds": seconds})
