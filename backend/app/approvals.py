from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid

from .db import Database, db as default_db
from .hub import Hub
from .overlay import Overlay, overlay as default_overlay

log = logging.getLogger("jarvis.approvals")

ALWAYS_SETTING = "approval_always"
ALWAYS_LIMIT = 100


def approval_key(tool: str, args: dict) -> str:
    """Stable identity for "always approve": tool plus exact arguments."""
    payload = json.dumps(
        args or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(f"{tool}\0{payload}".encode("utf-8")).hexdigest()


class Approvals:
    """Pending destructive tool calls waiting for a human decision.

    The desktop popup is the primary approval surface. Every request is mirrored
    into the overlay state file so it can show Approve/Deny without the browser.
    The WebSocket event is still emitted as a fallback for connected clients.

    "Always approve" remembers a tool call by its exact arguments. Identical
    calls then run without another prompt; a different command still asks.
    """

    def __init__(
        self,
        hub: Hub,
        timeout: float = 120,
        state: Overlay | None = None,
        database: Database | None = None,
    ) -> None:
        self.hub = hub
        self.timeout = timeout
        self.state = state or default_overlay
        self.db = database or default_db
        self.pending: dict[str, asyncio.Future[bool]] = {}
        self.calls: dict[str, dict] = {}
        self.always: dict[str, dict] = self._load_always()

    # ---- remembered approvals ------------------------------------------
    def _load_always(self) -> dict[str, dict]:
        try:
            raw = self.db.get_setting(ALWAYS_SETTING)
        except Exception:
            log.exception("could not read remembered approvals")
            return {}
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            log.warning("ignoring invalid remembered approvals")
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(key): value for key, value in data.items() if isinstance(value, dict)}

    def _save_always(self) -> None:
        try:
            self.db.set_setting(
                ALWAYS_SETTING,
                json.dumps(self.always, ensure_ascii=False, default=str),
            )
        except Exception:
            log.exception("could not save remembered approvals")

    def _remember(self, meta: dict) -> None:
        self.always[str(meta["key"])] = {
            "tool": meta["tool"],
            "args": meta["args"],
            "preview": meta["preview"],
            "risk": meta["risk"],
            "created_at": time.time(),
        }
        if len(self.always) > ALWAYS_LIMIT:
            oldest = min(
                self.always,
                key=lambda key: float(self.always[key].get("created_at") or 0),
            )
            self.always.pop(oldest, None)
        self._save_always()

    def is_always_approved(self, tool: str, args: dict) -> bool:
        return approval_key(tool, args) in self.always

    def always_snapshot(self) -> list[dict]:
        return [
            {"key": key, **value}
            for key, value in sorted(
                self.always.items(),
                key=lambda item: float(item[1].get("created_at") or 0),
                reverse=True,
            )
        ]

    def forget_always(self, key: str | None = None) -> int:
        if key is None:
            removed = len(self.always)
            self.always.clear()
        else:
            removed = 1 if self.always.pop(key, None) is not None else 0
        if removed:
            self._save_always()
        return removed

    # ---- pending decisions ---------------------------------------------
    async def request(self, tool: str, args: dict, preview: str, risk: str) -> bool:
        key = approval_key(tool, args)
        if key in self.always:
            log.info("auto-approved %s from remembered approval", tool)
            return True

        call_id = uuid.uuid4().hex[:12]
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self.pending[call_id] = future
        self.calls[call_id] = {
            "tool": tool,
            "args": args,
            "preview": preview,
            "risk": risk,
            "key": key,
        }
        self.state.set_approval(
            call_id=call_id,
            tool=tool,
            preview=preview,
            risk=risk,
        )
        await self.hub.broadcast(
            {
                "type": "approval_request",
                "id": call_id,
                "tool": tool,
                "arguments": args,
                "preview": preview,
                "risk": risk,
            }
        )
        try:
            return await asyncio.wait_for(future, timeout=self.timeout)
        except asyncio.TimeoutError:
            self.state.clear_approval(call_id)
            await self.hub.broadcast(
                {"type": "approval_resolved", "id": call_id, "approved": False}
            )
            return False
        finally:
            self.pending.pop(call_id, None)
            self.calls.pop(call_id, None)
            self.state.clear_approval(call_id)

    def resolve(self, call_id: str, approved: bool, always: bool = False) -> bool:
        future = self.pending.get(call_id)
        if future is None or future.done():
            return False
        meta = self.calls.get(call_id)
        if approved and always and meta:
            self._remember(meta)
        future.set_result(approved)
        self.state.clear_approval(call_id)
        return True

    async def cancel_all(self) -> None:
        """Deny and dismiss every queued approval, e.g. when chat is stopped."""
        for call_id, future in list(self.pending.items()):
            if future.done():
                continue
            future.set_result(False)
            self.state.clear_approval(call_id)
            await self.hub.broadcast(
                {"type": "approval_resolved", "id": call_id, "approved": False}
            )
