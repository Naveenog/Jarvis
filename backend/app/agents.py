from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .access import access
from .config import config
from .db import db
from .overlay import overlay
from .providers import get_provider
from .toolcalls import extract_text_tool_call
from .tools import execute, tools_schema


log = logging.getLogger("jarvis.agents")


@dataclass(frozen=True)
class AgentRole:
    name: str
    title: str
    description: str
    tools: tuple[str, ...]
    instructions: str


ROLES: dict[str, AgentRole] = {
    "research": AgentRole(
        name="research",
        title="Research agent",
        description="Searches the web, reads sources, and produces a cited research report.",
        tools=(
            "web_search",
            "fetch_url",
            "research_report",
            "create_document",
            "read_file",
            "search_files",
            "list_dir",
            "remember",
            "recall",
        ),
        instructions=(
            "For a full R&D report, call research_report with a specific topic and the "
            "requested format. It searches, reads, cites, saves, and exports the report. "
            "For a quick fact check, use web_search or fetch_url instead. "
            "Return the saved path and the two or three most important findings."
        ),
    ),
    "document": AgentRole(
        name="document",
        title="Document agent",
        description="Plans and writes complete documents in Markdown, DOCX, PDF, and related formats.",
        tools=(
            "create_document",
            "read_file",
            "read_data",
            "search_files",
            "list_dir",
            "write_file",
            "edit_file",
            "clipboard",
            "remember",
            "recall",
        ),
        instructions=(
            "Gather the facts you need, then write the complete document content yourself "
            "and call create_document once with a title, full content, and format. "
            "Do not leave placeholders. If the user supplied a path, pass it through. "
            "Return the saved path and a one-sentence description of the document."
        ),
    ),
    "media": AgentRole(
        name="media",
        title="Media agent",
        description="Manages YouTube playback, local media, playlists, and volume.",
        tools=(
            "play_youtube",
            "media_control",
            "set_volume",
            "create_playlist",
            "add_to_playlist",
            "list_playlists",
            "play_playlist",
            "delete_playlist",
            "notify",
        ),
        instructions=(
            "Use the playlist tools for playlist work. A track can be a song search, a "
            "YouTube URL, or a local media path. If the playlist name is ambiguous, list "
            "the playlists rather than guessing. After playback starts, return what is "
            "playing and how to control it."
        ),
    ),
    "app": AgentRole(
        name="app",
        title="App agent",
        description="Opens desktop apps and performs multi-step keyboard/mouse tasks in them.",
        tools=(
            "open_app",
            "open_path",
            "open_url",
            "list_windows",
            "focus_window",
            "type_text",
            "press_keys",
            "mouse_click",
            "scroll",
            "app_task",
            "screenshot",
            "clipboard",
            "system_info",
            "notify",
        ),
        instructions=(
            "Prefer app_task for a sequence of GUI actions so the user approves the whole "
            "job once. Open or focus the target window first. Be conservative: never click "
            "buttons that install software, delete data, or change system settings without "
            "the user's explicit request. Return each completed action and any failure."
        ),
    ),
    "data": AgentRole(
        name="data",
        title="Data agent",
        description="Reads local files and databases and reports concrete values.",
        tools=(
            "search_files",
            "list_dir",
            "read_file",
            "read_data",
            "query_sqlite",
            "system_info",
            "clipboard",
            "run_command",
            "write_file",
            "remember",
            "recall",
        ),
        instructions=(
            "Use read_data for CSV/TSV/JSON/JSONL/TOML/YAML/PDF/DOCX/spreadsheet files and "
            "query_sqlite for read-only SQLite queries. read_data starts with a deterministic "
            "profile of numeric totals and grouped sums; copy those exact figures and do not "
            "recompute them by hand. Inspect the schema before writing complex queries. Base "
            "every value on tool output; never invent numbers. Return the answer, the source "
            "path, and any important caveats."
        ),
    ),
}


def list_roles() -> list[dict]:
    return [
        {"name": role.name, "title": role.title, "description": role.description}
        for role in ROLES.values()
    ]


def _context_lines() -> list[str]:
    now = datetime.now()
    lines = [
        f"Current date and time: {now.strftime('%A, %d %B %Y, %I:%M %p')}.",
        access.prompt_summary(),
    ]
    playlists = db.list_playlists()
    if playlists:
        names = ", ".join(f"{item['name']} ({len(item['tracks'])} tracks)" for item in playlists[:20])
        lines.append(f"Local playlists: {names}.")
    else:
        lines.append("There are no local playlists yet.")
    return lines


def _filter_history(history: list[dict] | None) -> list[dict]:
    out: list[dict] = []
    for message in (history or [])[-8:]:
        role = str(message.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        content = " ".join(str(message.get("content") or "").split())
        if not content:
            continue
        out.append({"role": role, "content": content[:900]})
    return out


def _update_delegation_job(
    job_id: str,
    *,
    title: str | None = None,
    detail: str | None = None,
) -> bool:
    """Update the delegation job only while it is still the current job.

    A sub-agent may start its own long-running job (for example playlist
    playback). Once that happens, the delegation card must not overwrite the
    media card.
    """
    job = overlay.job_snapshot() or {}
    if not job_id or str(job.get("id") or "") != job_id:
        return False
    fields: dict[str, Any] = {}
    if title is not None:
        fields["title"] = title
    if detail is not None:
        fields["detail"] = detail
    if fields:
        overlay.update_job(job_id=job_id, **fields)
    return True


class SubAgentRunner:
    """Run a constrained tool-calling agent for one specialist role."""

    def __init__(self, hub: Any, approvals: Any, agent: Any) -> None:
        self.hub = hub
        self.approvals = approvals
        self.agent = agent

    async def _emit(self, event: dict) -> None:
        try:
            await self.hub.broadcast(event)
        except Exception:
            pass

    async def run(self, role_name: str, task: str, history: list[dict] | None = None) -> str:
        role = ROLES.get(str(role_name or "").strip().lower())
        task = " ".join(str(task or "").split()).strip()
        if role is None:
            available = ", ".join(ROLES)
            return f"Unknown agent '{role_name}'. Available agents: {available}."
        if not task:
            return "The delegated task was empty."

        provider = get_provider(self.agent.provider_name)
        model = self.agent.model
        tools = tools_schema(list(role.tools))
        allowed = set(role.tools)
        system = (
            f"You are the {role.title} inside Jarvis, a local desktop assistant. "
            "Work autonomously on the delegated task and use the tools available to you. "
            "Do not ask the user for permission in text; approval prompts are handled by "
            "the desktop UI when a tool requires them. Do not call unavailable tools. "
            "Do not delegate to another agent. "
            f"Role instructions: {role.instructions}\n"
            + "\n".join(_context_lines())
        )
        messages: list[dict] = [{"role": "system", "content": system}]
        messages.extend(_filter_history(history))
        messages.append({"role": "user", "content": f"Delegated task: {task}"})

        await self._emit(
            {
                "type": "agent",
                "agent": role.name,
                "title": role.title,
                "status": "working",
                "detail": task[:220],
            }
        )
        current_job = overlay.job_snapshot() or {}
        delegation_job_id = str(current_job.get("id") or "")
        _update_delegation_job(
            delegation_job_id,
            title=f"{role.title}: {task[:60]}",
            detail="Working",
        )
        await self._emit({"type": "job", "job": overlay.job_snapshot()})

        max_rounds = max(2, min(10, int(config.llm.max_tool_rounds) + 2))
        final_text = ""
        last_result = ""
        try:
            for round_index in range(max_rounds):
                round_text = ""
                calls = []
                async for chunk in provider.stream_chat(
                    model=model,
                    messages=messages,
                    tools=tools,
                    temperature=max(0.2, float(config.llm.temperature) - 0.2),
                ):
                    if chunk.text:
                        round_text += chunk.text
                    if chunk.tool_calls:
                        calls.extend(chunk.tool_calls)
                if not calls:
                    recovered = extract_text_tool_call(round_text, allowed)
                    if recovered:
                        log.info(
                            "Recovered text tool call for %s: %s",
                            role.name,
                            recovered.call.name,
                        )
                        calls = [recovered.call]
                        round_text = recovered.text
                if round_text.strip():
                    final_text = round_text.strip()
                if not calls:
                    break
                messages.append(
                    {
                        "role": "assistant",
                        "content": round_text,
                        "tool_calls": [call.as_openai() for call in calls],
                    }
                )
                for call in calls:
                    if _update_delegation_job(delegation_job_id, detail=f"{call.name}…"):
                        await self._emit({"type": "job", "job": overlay.job_snapshot()})
                    result, ok = await execute(call, self.approvals, allowed=allowed)
                    last_result = result
                    await self._emit(
                        {
                            "type": "agent",
                            "agent": role.name,
                            "title": role.title,
                            "status": "tool",
                            "tool": call.name,
                            "ok": ok,
                            "detail": result[:300],
                        }
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "tool_name": call.name,
                            "name": call.name,
                            "content": result,
                        }
                    )
                    if _update_delegation_job(
                        delegation_job_id, detail=f"{call.name}: {result[:120]}"
                    ):
                        await self._emit({"type": "job", "job": overlay.job_snapshot()})
                if round_index == max_rounds - 1 and not final_text:
                    final_text = last_result
        except asyncio.CancelledError:
            await self._emit(
                {
                    "type": "agent",
                    "agent": role.name,
                    "title": role.title,
                    "status": "stopped",
                    "detail": "Delegated task stopped.",
                }
            )
            raise
        except Exception as exc:
            log.exception("Sub-agent %s failed", role.name)
            await self._emit(
                {
                    "type": "agent",
                    "agent": role.name,
                    "title": role.title,
                    "status": "error",
                    "detail": str(exc)[:300],
                }
            )
            return f"The {role.title} failed: {type(exc).__name__}: {exc}"

        result = (final_text or last_result or "The delegated task finished without a summary.").strip()
        if len(result) > 6000:
            result = result[:6000] + "\n… (truncated)"
        await self._emit(
            {
                "type": "agent",
                "agent": role.name,
                "title": role.title,
                "status": "done",
                "detail": result[:400],
            }
        )
        return result


class Orchestrator:
    def __init__(self, runner: SubAgentRunner) -> None:
        self.runner = runner

    async def delegate(self, role: str, task: str, history: list[dict] | None = None) -> str:
        return await self.runner.run(role, task, history=history)

    @staticmethod
    def roles() -> list[dict]:
        return list_roles()


_ORCHESTRATOR: Orchestrator | None = None


def set_orchestrator(orchestrator: Orchestrator | None) -> None:
    global _ORCHESTRATOR
    _ORCHESTRATOR = orchestrator


def get_orchestrator() -> Orchestrator | None:
    return _ORCHESTRATOR
