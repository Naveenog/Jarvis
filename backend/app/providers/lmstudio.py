from __future__ import annotations

import json
import uuid
from typing import AsyncIterator

import httpx

from .base import ChatChunk, ToolCall


class LMStudioProvider:
    name = "lmstudio"

    def __init__(self, base_url: str, max_tokens: int = 2048) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max(128, int(max_tokens))

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(600, connect=3),
            headers={"Authorization": "Bearer lm-studio"},
        )

    async def healthy(self) -> bool:
        try:
            async with self._client() as c:
                r = await c.get("/v1/models")
                return r.status_code == 200
        except Exception:
            return False

    async def list_models(self) -> list[dict]:
        try:
            async with self._client() as c:
                r = await c.get("/v1/models")
                r.raise_for_status()
                data = r.json()
        except Exception:
            return []
        out = []
        for m in data.get("data", []):
            mid = m.get("id")
            if not mid:
                continue
            out.append({"id": mid, "name": mid, "provider": self.name})
        out.sort(key=lambda m: m["name"])
        return out

    async def stream_chat(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict] | None,
        temperature: float,
        max_tokens: int | None = None,
    ) -> AsyncIterator[ChatChunk]:
        limit = self.max_tokens if max_tokens is None else max(128, int(max_tokens))
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": limit,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        pending: dict[int, dict] = {}

        async with self._client() as c:
            async with c.stream("POST", "/v1/chat/completions", json=payload) as r:
                if r.status_code >= 400:
                    body = (await r.aread()).decode("utf-8", "replace")
                    raise RuntimeError(f"LM Studio error {r.status_code}: {body[:600]}")
                async for line in r.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text = delta.get("content") or ""
                    if text:
                        yield ChatChunk(text=text)
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = pending.setdefault(
                            idx, {"id": "", "name": "", "arguments": ""}
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]

        calls: list[ToolCall] = []
        for idx in sorted(pending):
            slot = pending[idx]
            if not slot["name"]:
                continue
            try:
                args = json.loads(slot["arguments"]) if slot["arguments"] else {}
            except json.JSONDecodeError:
                args = {"_raw": slot["arguments"]}
            calls.append(
                ToolCall(
                    id=slot["id"] or f"call_{uuid.uuid4().hex[:8]}",
                    name=slot["name"],
                    arguments=args,
                )
            )
        if calls:
            yield ChatChunk(tool_calls=calls)
        yield ChatChunk(done=True)
