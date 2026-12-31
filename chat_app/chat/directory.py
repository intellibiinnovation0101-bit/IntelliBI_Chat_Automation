"""Where the chat service learns who may chat and who has been signed out. Identity is the only source of truth:
  * /api/chat/directory   - every person who is currently eligible (name, department, designation, branch, status)
  * /api/revocations      - people whose IntelliBI sign-in was ended (employee left, suspended, password reset ...)
For tests and demos a JSON file can stand in for Identity."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List

import ssl
import urllib.request


class FileDirectory:
    def __init__(self, path: str):
        self.path = path

    async def people(self) -> List[Dict[str, Any]]:
        with open(self.path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d.get("people", d) if isinstance(d, dict) else d

    async def revoked_since(self, since: int) -> Dict[str, Any]:
        return {"items": [], "last": since}

    async def away(self) -> Dict[str, Any]:
        p = getattr(self, "away_path", "")
        if not p or not os.path.exists(p):
            return {"ok": True, "people": [], "as_of": 0}
        with open(p, "r", encoding="utf-8") as f:
            return {"ok": True, **json.load(f)}


class IdentityDirectory:
    def __init__(self, base_url: str, secret_path: str, verify_tls: bool = True, app: str = "chat"):
        self.base, self.secret_path, self.verify, self.app = base_url.rstrip("/"), secret_path, verify_tls, app

    def _secret(self) -> str:
        with open(self.secret_path, "r", encoding="utf-8") as f:
            return f.read().strip()

    def _post_sync(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        body = {**body, "app": self.app, "secret": self._secret()}
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST", headers={"content-type": "application/json", "x-ibi": "1"})
        ctx = None if self.verify else ssl._create_unverified_context()
        with urllib.request.urlopen(req, timeout=10, context=ctx) as r:      # standard library only: no extra package to install
            return json.loads(r.read().decode())

    async def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        import asyncio
        return await asyncio.to_thread(self._post_sync, path, body)

    async def people(self) -> List[Dict[str, Any]]:
        r = await self._post("/api/chat/directory", {})
        if not r.get("ok"):
            raise RuntimeError("identity refused the directory request")
        return list(r.get("people") or [])

    async def revoked_since(self, since: int) -> Dict[str, Any]:
        return await self._post("/api/revocations", {"since": since})

    async def away(self) -> Dict[str, Any]:
        """Who HRIntel says is on leave without a punch-in (only emp_id and last day). An Identity that does not know this request simply gives nothing."""
        return await self._post("/api/chat/away", {})


def make_directory(settings) -> Any:
    if settings.directory_file:
        d = FileDirectory(settings.path(settings.directory_file))
        d.away_path = settings.path(settings.away_file) if settings.away_file else ""
        return d
    return IdentityDirectory(settings.identity_internal_url or settings.identity_url, settings.path(settings.client_secret_path), settings.verify_tls)
