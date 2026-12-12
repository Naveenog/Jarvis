from __future__ import annotations

import ast
import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Iterator

from .providers.base import ToolCall


@dataclass
class TextToolCall:
    """A tool call recovered from a model that printed JSON instead of using
    the native tool-call channel."""

    call: ToolCall
    text: str


# Some local models put the tool name in ``name`` and the real arguments beside
# it. These aliases let a few common argument names survive that shape.
_ARG_ALIASES: dict[str, dict[str, str]] = {
    "open_app": {"app": "name", "application": "name"},
    "focus_window": {"window": "title", "app": "title", "query": "title"},
    "create_playlist": {"playlist": "name", "playlist_name": "name"},
    "add_to_playlist": {"playlist": "name", "playlist_name": "name"},
    "play_playlist": {"playlist": "name", "playlist_name": "name"},
    "delete_playlist": {"playlist": "name", "playlist_name": "name"},
    "research_report": {"query": "topic"},
    "read_data": {"file": "path", "filename": "path"},
    "read_file": {"file": "path", "filename": "path"},
    "write_file": {"file": "path", "filename": "path"},
    "edit_file": {"file": "path", "filename": "path"},
    "delegate_task": {"role": "agent"},
}

_NAME_KEYS = ("name", "tool", "tool_name")
_ARGS_KEYS = ("arguments", "args", "parameters")


def _repair_json(text: str) -> str:
    """Repair common near-JSON produced by small local models.

    Examples seen in practice:
      {"name":"notify","parameters{"message":"hi"}}
      {'name': 'notify', 'parameters': {'message': 'hi'}}
    """
    repaired = re.sub(
        r'"(arguments|args|parameters|properties)"?\s*\{', r'"\1":{', text
    )
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    return repaired


def _objects(text: str) -> Iterator[tuple[dict[str, Any], int, int]]:
    """Yield JSON objects embedded in model text.

    Uses ``raw_decode`` at each opening brace so objects inside prose or fenced
    code blocks are found without a greedy regex.
    """
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, end = decoder.raw_decode(text, index)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(value, dict):
            yield value, index, end


def _tool_name(obj: dict[str, Any]) -> str:
    for key in _NAME_KEYS:
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    function = obj.get("function")
    if isinstance(function, dict):
        value = function.get("name")
        if isinstance(value, str) and value.strip():
            return value.strip()
    call = obj.get("tool_call")
    if isinstance(call, dict):
        return _tool_name(call)
    return ""


def _as_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _apply_aliases(name: str, args: dict[str, Any]) -> dict[str, Any]:
    out = dict(args)
    for old, new in _ARG_ALIASES.get(name, {}).items():
        if old in out and new not in out:
            out[new] = out.pop(old)
    return out


def _arguments(obj: dict[str, Any], name: str) -> dict[str, Any]:
    for key in _ARGS_KEYS:
        parsed = _as_dict(obj.get(key))
        if parsed is not None:
            return _apply_aliases(name, parsed)
    function = obj.get("function")
    if isinstance(function, dict):
        parsed = _as_dict(function.get("arguments"))
        if parsed is not None:
            return _apply_aliases(name, parsed)
    call = obj.get("tool_call")
    if isinstance(call, dict):
        return _arguments(call, name)

    # Arguments were printed as siblings of the tool name.
    args = {
        key: value
        for key, value in obj.items()
        if key not in {*_NAME_KEYS, "function", "tool_call", "type"}
    }
    return _apply_aliases(name, args)


def clean_history(history: list[dict], allowed: set[str] | None = None) -> list[dict]:
    """Drop raw tool-call JSON that earlier model turns stored as chat text.

    The raw JSON is not a useful conversation turn and tends to teach small
    models to keep printing JSON instead of answering.  Prose surrounding a
    recovered call is kept; the call itself is not replayed.
    """
    cleaned: list[dict] = []
    toolish = re.compile(
        r'"(?:name|tool|tool_name|function|parameters|arguments|args|tool_calls|status)"\s*[:{]'
    )
    for msg in history:
        if msg.get("role") != "assistant":
            cleaned.append(msg)
            continue
        content = str(msg.get("content") or "")
        if content.lstrip().startswith("{") or toolish.search(content):
            recovered = extract_text_tool_call(content, allowed)
            if recovered is not None:
                content = recovered.text
            elif content.lstrip().startswith("{"):
                content = ""
        if content.strip() or msg.get("tool_calls"):
            cleaned.append({**msg, "content": content[:4000]})
    return cleaned


def _literal_call(text: str, allowed: set[str] | None) -> TextToolCall | None:
    """Recover a Python-style dict (single quotes/unquoted-ish) printed as text."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = ast.literal_eval(text[start : end + 1])
    except (ValueError, SyntaxError):
        return None
    if not isinstance(obj, dict):
        return None
    name = _tool_name(obj)
    if not name:
        return None
    if allowed is not None and name not in allowed:
        return None
    call = ToolCall(
        id=f"call_{uuid.uuid4().hex[:8]}",
        name=name,
        arguments=_arguments(obj, name),
    )
    remaining = (text[:start] + text[end + 1 :]).strip()
    remaining = re.sub(r"```[a-zA-Z0-9_+-]*[ \t]*", "", remaining).strip()
    return TextToolCall(call=call, text=remaining)


def extract_text_tool_call(
    text: str, allowed: set[str] | None = None
) -> TextToolCall | None:
    """Recover the first valid tool call printed as JSON in ``text``.

    Returns the call and the surrounding text with the JSON object removed.
    Unknown names, malformed objects, and ordinary JSON answers are ignored.
    """
    if not text or "{" not in text:
        return None
    candidates = [text]
    repaired = _repair_json(text)
    if repaired != text:
        candidates.append(repaired)
    for source in candidates:
        for obj, start, end in _objects(source):
            name = _tool_name(obj)
            if not name:
                continue
            if allowed is not None and name not in allowed:
                continue
            call = ToolCall(
                id=f"call_{uuid.uuid4().hex[:8]}",
                name=name,
                arguments=_arguments(obj, name),
            )
            remaining = (source[:start] + source[end:]).strip()
            # A fenced block leaves empty ```json / ``` markers behind once the
            # object inside it is removed.
            remaining = re.sub(r"```[a-zA-Z0-9_+-]*[ \t]*", "", remaining).strip()
            return TextToolCall(call=call, text=remaining)
    return _literal_call(text, allowed)
