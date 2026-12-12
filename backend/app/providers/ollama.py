from __future__ import annotations

import json
import uuid
from typing import AsyncIterator

import httpx

from .base import ChatChunk, ToolCall


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, num_ctx: int = 8192, num_predict: int = 2048) -> None:
        self.base_url = base_url.rstrip("/")
        self.num_ctx = max(2048, int(num_ctx))
        self.num_predict = max(128, int(num_predict))

    def _client(self) -> httpx.AsyncClient:
        # Long read timeout: a cold model load can take a while.
        return httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(600, connect=3))

    async def healthy(self) -> bool:
        try:
            async with self._client() as c:
                r = await c.get("/api/tags")
                return r.status_code == 200
        except Exception:
            return False

    async def list_models(self) -> list[dict]:
        try:
            async with self._client() as c:
                r = await c.get("/api/tags")
                r.raise_for_status()
                data = r.json()
        except Exception:
            return []
        out = []
        for m in data.get("models", []):
            name = m.get("name") or m.get("model")
            if not name:
                continue
            details = m.get("details") or {}
            out.append(
                {
                    "id": name,
                    "name": name,
                    "size": m.get("size"),
                    "family": details.get("family"),
                    "params": details.get("parameter_size"),
                    "provider": self.name,
                }
            )
        out.sort(key=lambda m: m["name"])
        return out

    @staticmethod
    def _convert_messages(messages: list[dict]) -> list[dict]:
        out = []
        for msg in messages:
            item = {"role": msg.get("role"), "content": msg.get("content", "")}
            if msg.get("tool_calls"):
                calls = []
                for call in msg["tool_calls"]:
                    fn = call.get("function", {})
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    calls.append({"function": {"name": fn.get("name"), "arguments": args or {}}})
                item["tool_calls"] = calls
            if msg.get("role") == "tool":
                item["tool_name"] = msg.get("tool_name") or msg.get("name") or ""
            out.append(item)
        return out

    async def stream_chat(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict] | None,
        temperature: float,
        max_tokens: int | None = None,
    ) -> AsyncIterator[ChatChunk]:
        predict = self.num_predict if max_tokens is None else max(128, int(max_tokens))
        payload: dict = {
            "model": model,
            "messages": self._convert_messages(messages),
            "stream": True,
            "options": {
                "temperature": temperature,
                "num_ctx": self.num_ctx,
                "num_predict": predict,
            },
        }
        if tools:
            payload["tools"] = tools

        async with self._client() as c:
            async with c.stream("POST", "/api/chat", json=payload) as r:
                if r.status_code >= 400:
                    body = (await r.aread()).decode("utf-8", "replace")
                    raise RuntimeError(f"Ollama error {r.status_code}: {body[:600]}")
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("error"):
                        raise RuntimeError(f"Ollama error: {obj['error']}")
                    msg = obj.get("message") or {}
                    content = msg.get("content") or ""
                    calls: list[ToolCall] = []
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        args = fn.get("arguments")
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {"_raw": args}
                        calls.append(
                            ToolCall(
                                id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                                name=fn.get("name") or "",
                                arguments=args or {},
                            )
                        )
                    if content or calls:
                        yield ChatChunk(text=content, tool_calls=calls)
                    if obj.get("done"):
                        yield ChatChunk(done=True)
                        return
