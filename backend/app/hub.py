from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import WebSocket

from .overlay import overlay


class Hub:
    """Broadcast events to every connected UI."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.state = "idle"

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def send(self, ws: WebSocket, event: dict) -> None:
        try:
            await ws.send_text(json.dumps(event, default=str))
        except Exception:
            self.disconnect(ws)

    async def broadcast(self, event: dict[str, Any]) -> None:
        if not self.clients:
            return
        payload = json.dumps(event, default=str)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    def broadcast_threadsafe(self, event: dict[str, Any]) -> None:
        """Call from worker threads (audio callbacks, tool threads)."""
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(event), self.loop)

    async def set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state
        if state in ("idle", "listening", "thinking"):
            # A new turn starts with no text; the transcript or first token
            # replaces this once it is available.
            overlay.update(state=state, role="", text="")
        else:
            overlay.set_state(state)
        await self.broadcast({"type": "state", "state": state})
