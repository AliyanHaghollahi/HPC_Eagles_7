"""Periodic delta sync between a local tier (edge or fog) and the cloud.

Every `interval_s` seconds (the sync window) the agent:
  1. PUSHes local changes since its last push (records not received from the cloud)
  2. PULLs cloud changes since its last pull
Conflicts are resolved with last-writer-wins on (updated_at, origin).

What may flow where (enforced again on the cloud side):
  edge : push personal (encrypted, edge-only facts skipped) | pull personal (decrypted)
  fog  : push map      | pull map             (personal data never reaches the fog)

Cursors are stored in the local database, so a tier that restarts with its disk
intact resumes where it left off, and a tier whose disk was wiped starts from 0
and re-downloads everything it is allowed to hold (recovery).
"""
from __future__ import annotations

import asyncio
import json
import time

import httpx

from .store import Store

SYNC_PLAN = {
    "edge": {"push": ["personal"], "pull": ["personal"]},   # v2: the edge no longer caches the map
    "fog": {"push": ["map"], "pull": ["map"]},
}


class SyncAgent:
    def __init__(self, role: str, store: Store, cloud_url: str, interval_s: float,
                 push_on_write: bool = False, timeout_s: float = 2.0, vault=None, skip_keys=None):
        self.role = role
        self.store = store
        self.cloud_url = cloud_url.rstrip("/")
        self.interval_s = interval_s
        self.push_on_write = push_on_write
        self.timeout_s = timeout_s
        self.plan = SYNC_PLAN[role]
        self.vault = vault              # encrypts personal values before they leave the edge
        self.skip_keys = skip_keys or set()  # edge-only facts: never sent to the cloud
        self.paused = False
        # Created inside the running event loop (see _primitives): on Python 3.9 an Event/Lock
        # made outside the loop is bound to the wrong loop and the sync task silently dies.
        self._wake: asyncio.Event | None = None
        self._lock: asyncio.Lock | None = None
        self.stats = {"rounds": 0, "ok": 0, "failed": 0, "requests": 0, "bytes": 0,
                      "pushed": 0, "pulled": 0, "last_ok": None}

    def _primitives(self) -> None:
        if self._wake is None:
            self._wake, self._lock = asyncio.Event(), asyncio.Lock()

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def notify_write(self) -> None:
        if self.push_on_write:
            self.wake()

    async def run(self) -> None:
        self._primitives()
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            self._client = client
            while True:
                await self.sync_once()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self.interval_s)
                except asyncio.TimeoutError:
                    pass
                self._wake.clear()

    async def sync_once(self) -> bool:
        if self.paused:
            return False
        self._primitives()
        async with self._lock:
            self.stats["rounds"] += 1
            try:
                for ns in self.plan["push"]:
                    cursor = int(self.store.meta_get(f"push_cursor:{ns}", 0))
                    recs, max_seq = self.store.changes_since(ns, cursor, exclude_origin="cloud")
                    if ns == "personal":
                        recs = [r for r in recs if r["key"] not in self.skip_keys]
                        if self.vault:
                            recs = [{**r, "value": self.vault.encrypt(r["value"])} for r in recs]
                    body = {"origin": self.role, "ns": ns, "records": recs}
                    r = await self._client.post(f"{self.cloud_url}/sync/push", json=body)
                    r.raise_for_status()
                    self._count(body, r)
                    self.store.meta_set(f"push_cursor:{ns}", max_seq)
                    self.stats["pushed"] += len(recs)
                    if recs:
                        enc = " (encrypted)" if ns == "personal" and self.vault else ""
                        self._say(f"sync: sent {len(recs)} {ns} change(s) to the cloud{enc}")
                for ns in self.plan["pull"]:
                    cursor = int(self.store.meta_get(f"pull_cursor:{ns}", 0))
                    r = await self._client.get(
                        f"{self.cloud_url}/sync/pull",
                        params={"ns": ns, "since": cursor, "requester": self.role},
                    )
                    r.raise_for_status()
                    data = r.json()
                    self._count(None, r)
                    changed = 0  # echoes of our own pushes change nothing (last-writer-wins)
                    for rec in data["records"]:
                        value = rec["value"]
                        if ns == "personal" and self.vault:
                            value = self.vault.decrypt(value)
                        changed += bool(self.store.put(ns, rec["key"], value, origin=rec["origin"],
                                                       updated_at=rec["updated_at"]))
                    self.store.meta_set(f"pull_cursor:{ns}", data["cursor"])
                    self.stats["pulled"] += len(data["records"])
                    if changed:
                        self._say(f"sync: got {changed} {ns} change(s) from the cloud")
                self.stats["ok"] += 1
                self.stats["last_ok"] = time.time()
                self.store.meta_set("last_sync_ok", self.stats["last_ok"])
                return True
            except (httpx.HTTPError, OSError):
                self.stats["failed"] += 1
                return False

    def _say(self, msg: str) -> None:
        print(f"{time.strftime('%H:%M:%S')}  {self.role.upper():5s}  {msg}", flush=True)

    def _count(self, body, resp) -> None:
        self.stats["requests"] += 1
        self.stats["bytes"] += len(resp.content) + (len(json.dumps(body)) if body else 0)
