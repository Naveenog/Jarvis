from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

from .access import access, display_path
from .approvals import Approvals
from .config import config
from .db import db
from .documents import (
    clean_document_text,
    document_system_prompt,
    extract_path,
    is_document_request,
    plan_document,
    save_document,
)
from .hub import Hub
from .media_intent import MediaIntent, classify_media_request
from .overlay import overlay
from .providers import get_provider
from .providers.base import ToolCall
from .research import (
    extract_data_path,
    extract_format,
    extract_topic,
    get_research_service,
    is_delegation_request,
    is_local_data_request,
    is_research_request,
)
from .toolcalls import clean_history, extract_text_tool_call
from .tools import (
    REGISTRY,
    execute,
    last_media_query,
    media_is_active,
    media_status,
    tools_schema,
)
from .voice.tts import TTS


log = logging.getLogger("jarvis.agent")


DATA_TOOL_ALLOW = {
    "read_data",
    "query_sqlite",
    "read_file",
    "search_files",
    "list_dir",
    "open_path",
    "create_document",
    "write_file",
    "edit_file",
    "run_command",
    "system_info",
    "remember",
    "recall",
}

# Small local models are distracted by a 40-tool schema and will call notify or
# screenshot for a greeting. Only expose tools when the request actually looks
# like an action, a live-data question, or a reply to a pending question.
_ACTION_WORDS = re.compile(
    r"\b(?:play|pause|resume|skip|stop|open|launch|run|execute|write|create|"
    r"add|remove|delete|set|change|turn|take|screenshot|notify|remind|"
    r"remember|forget|search|find|list|read|summari[sz]e|research|report|"
    r"send|type|click|press|focus|install|update|download|upload|convert|"
    r"extract|generate|build|move|copy|rename|organi[sz]e|schedule|start|"
    r"kill|shuffle|mute|unmute|next|previous|close|minimi[sz]e|maximi[sz]e|"
    r"fullscreen|delegate|playlist|folder|directory|apps?|browser|window)\b",
    re.IGNORECASE,
)
_LIVE_DATA_WORDS = re.compile(
    r"\b(?:weather|forecast|news|headlines|stock|share price|exchange rate|"
    r"score|scores|latest|internet|online|web)\b",
    re.IGNORECASE,
)
_FOLLOWUP_WORDS = re.compile(
    r"^\s*(?:yes|yeah|yep|no|nope|ok(?:ay)?|do it|go ahead|proceed|continue|"
    r"retry|try again|never mind)\b",
    re.IGNORECASE,
)
_MEDIA_CONTEXT_WORDS = re.compile(
    r"\b(?:song|songs|music|track|tracks|playlist|album|soundtrack|melody|"
    r"tune|youtube|video|movie|film|podcast|audio|playing|paused|media)\b",
    re.IGNORECASE,
)
_MEDIA_TROUBLE_WORDS = re.compile(
    r"\b(?:not playing|no sound|can'?t hear|cannot hear|not audible|"
    r"silent|muted|media status|what(?:'s| is) playing|"
    r"what\s+(?:song|track|music)\b[^?]*\bplaying\b|"
    r"which song|is (?:it|that|this) playing|nothing is playing)\b",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(
    r"^\s*(?:what|which|who|whose|why|how|when|where|is|are|do|does|did|"
    r"can|could|would|should|tell me)\b",
    re.IGNORECASE,
)
_UI_CLOSE = re.compile(
    r"(?i)\b(?:exit|close|dismiss|hide)\b[^.!?\n]{0,80}"
    r"\b(?:document|report|research|tab|panel|section|editor|live\s+document)\b"
)
_ACTION_CLAIM = re.compile(
    r"\b(?:I(?:'ve| have)? (?:added|created|played|opened|written|saved|"
    r"deleted|set|sent|started|stopped|paused|resumed|skipped|moved|copied|"
    r"installed|updated|downloaded|ran|executed|focused|changed)|"
    r"I(?:'m| am) (?:now )?playing|I(?:'m| am) trying to play|"
    r"I called the \w+ tool|"
    r"The (?:music|song|video|playlist|track)\b[^.!?\n]{0,80}"
    r"\bis (?:now )?playing|"
    r"(?:The|It's|It is) (?:now )?playing|"
    r"(?:Done|All set)\.?\s*$)",
    re.IGNORECASE,
)
_TOOL_FAILURE = re.compile(
    r"\b(?:error|couldn't|could not|can't|cannot|failed|not found|unable|"
    r"didn't|did not|no playlist|not a directory|not playing|"
    r"no controllable media player|unavailable|did not start|"
    r"hasn't started|isn't playing|couldn't quite match|"
    r"more than one playlist)\b",
    re.IGNORECASE,
)


def _normalize_media_call(call: ToolCall, user_text: str) -> ToolCall:
    """Correct common play_youtube argument mistakes from small models.

    A song request should never open a video window just because the model set
    audio_only=false, and a request for all songs from a movie should queue
    several tracks instead of one.
    """
    if call.name != "play_youtube" or not isinstance(call.arguments, dict):
        return call
    args = dict(call.arguments)
    if (
        _MEDIA_CONTEXT_WORDS.search(user_text)
        and not re.search(r"\b(?:video|movie|film|trailer|teaser|clip)\b", user_text, re.I)
        and args.get("audio_only") is not True
    ):
        args["audio_only"] = True
    if re.search(
        r"\b(?:all\s+(?:the\s+)?songs|songs\s+from|album|soundtrack|one\s+by\s+one)\b",
        user_text,
        re.I,
    ):
        try:
            count = int(args.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        if count < 5:
            args["count"] = 5
    return ToolCall(id=call.id, name=call.name, arguments=args)


def needs_tools(user_text: str, history: list[dict]) -> bool:
    if (
        _ACTION_WORDS.search(user_text)
        or _LIVE_DATA_WORDS.search(user_text)
        or _FOLLOWUP_WORDS.match(user_text)
        or _MEDIA_TROUBLE_WORDS.search(user_text)
    ):
        return True
    # "Flaming song from the movies." has no verb, but in a media conversation
    # it is a playback follow-up. A question such as "What is your favourite
    # song?" stays conversational.
    if _MEDIA_CONTEXT_WORDS.search(user_text):
        previous = ""
        if history and history[-1].get("role") == "assistant":
            previous = str(history[-1].get("content") or "")
        if (
            not _QUESTION_START.match(user_text)
            or (previous and _MEDIA_CONTEXT_WORDS.search(previous))
        ):
            return True
    # A short answer to Jarvis's own question may be the missing argument for
    # the action it was about to take.
    if history and history[-1].get("role") == "assistant":
        previous = str(history[-1].get("content") or "").strip()
        if previous.endswith("?") and len(user_text.split()) <= 12:
            return True
        if (
            _MEDIA_CONTEXT_WORDS.search(previous)
            and len(user_text.split()) <= 14
            and not _QUESTION_START.match(user_text)
        ):
            return True
    return False


def system_prompt(
    user_text: str,
    *,
    data_turn: bool = False,
    allowed_names: set[str] | None = None,
    tools_enabled: bool = True,
) -> str:
    facts = db.search_facts(user_text, limit=6)
    now = datetime.now()
    lines = [
        "You are Jarvis, a local voice assistant running on the user's Arch Linux / Hyprland desktop.",
        "You are speaking out loud: keep answers short, natural, and conversational (usually 1-3 sentences).",
        "Never use markdown tables, code blocks, or emoji in normal conversation.",
        "Match the user's language: reply in Tamil if they speak Tamil, otherwise in English.",
        "Tool arguments must always be plain English regardless of the conversation language.",
        "You can control the computer only through your tools. Never claim an action happened unless a tool returned success.",
        "Call tools only when the user asks for an action or needs live data; do not call notify, screenshot, or other tools just to accompany a normal answer.",
        "If a tool needs a parameter you do not have, ask one short clarifying question instead of guessing.",
        "After a tool runs, briefly tell the user the outcome, not the raw JSON.",
        "Act autonomously for clear commands. If the user says play, pause, resume, skip, stop, open, run, or write, call the matching tool immediately instead of only explaining how.",
        "To play a song or video on YouTube, call play_youtube with a specific search query (song + artist). Set audio_only=true for songs/music and false for videos. For all songs from a movie or album, pass count=5 so the tracks are queued. Never just open a YouTube search page when play_youtube can play it.",
        "To pause, resume, toggle, skip, go back, or stop the current YouTube/media playback, call media_control immediately. Use play, pause, play-pause, next, previous, or stop.",
        "To check what is actually playing, paused, or silent, call media_status. Never claim playback worked just because you called play_youtube; report a failure honestly and offer to try another version.",
        "When the user asks you to run a shell command or script, call run_command with the exact command. The UI will request approval when required.",
        "When the user asks you to write or create a document, write the requested content directly; Jarvis streams document-writing turns into the live UI editor.",
        "For deep research, R&D analysis, literature reviews, due diligence, competitive/market analysis, or a report that needs sources, use the research workflow. It searches the web, reads sources, writes a cited report, and saves it. Do not answer a research request from memory alone.",
        "Playlists are stored locally. Use create_playlist, add_to_playlist, list_playlists, play_playlist, and delete_playlist. A track can be a song search, a YouTube URL, or a local media path. If the user names a playlist, call play_playlist with the name they said; spacing, case, and words like 'playlist' are matched loosely. If several playlists match, ask which one.",
        "For structured local data, use read_data for CSV, TSV, JSON, JSONL, TOML, YAML, PDF, DOCX, spreadsheets, or SQLite schema. read_data begins with a deterministic profile of totals and grouped sums; copy those exact numbers instead of recalculating them. Use query_sqlite for read-only SQLite SELECT queries. Base answers on the returned values, never on guesses.",
        "Use delegate_task only for a genuinely multi-step specialist job (research, document, media, app, or data) or when the user explicitly names an agent. Do not delegate a single action, a one-word request, or a UI navigation request such as 'exit the report'. Never create or write a file just to represent a word like exit, close, or reopen.",
        "For GUI work in apps, use open_app, focus_window, app_task, mouse_click, type_text, and press_keys. Prefer dedicated tools for documents, media, files, and data; use app_task when the task must be performed through the app's interface. app_task asks for one approval for the whole sequence.",
        f"Current date and time: {now.strftime('%A, %d %B %Y, %I:%M %p')}.",
        access.prompt_summary(),
        "To change files, read them first, then use edit_file for targeted replacements or write_file for new or complete files. Prefer edit_file. If the user asks to undo a file change Jarvis made, use undo_file_change.",
        "When the user mentions a file or folder by name (not a full path), use search_files or pass the name directly to read_file/list_dir/edit_file; Jarvis can resolve names.",
        "If a file path is ambiguous, use search_files and pick the best match or ask a short clarifying question.",
        "File access is granted only by the user's phrase 'I give you access to <path>' or the UI access panel. Never claim access to a path that is not listed above. If access is missing, tell the user the exact grant command.",
    ]
    if tools_enabled:
        names = REGISTRY if allowed_names is None else allowed_names
        lines.insert(
            -6,
            "Available tools: " + ", ".join(sorted(names)),
        )
        lines.append(
            "Never call notify, screenshot, or another side-effect tool for a "
            "greeting, thanks, or normal conversation. Answer those directly."
        )
    else:
        lines.append(
            "No tools are available for this turn. Answer directly from the "
            "conversation and your knowledge. Never print JSON, tool-call "
            "syntax, or a claim that you used a tool."
        )
    if data_turn:
        lines.append(
            "This request refers to local data. Read it with read_data or query_sqlite first; "
            "read_data includes authoritative totals in its deterministic profile, so copy "
            "those exact figures instead of summing preview rows yourself. Do not use "
            "web/research tools, do not invent rows or totals, and use create_document if the "
            "user asks for a report or file."
        )
    if facts:
        lines.append("Things you remember about the user: " + " | ".join(facts))
    return "\n".join(lines)


class Agent:
    def __init__(self, hub: Hub, tts: TTS, approvals: Approvals) -> None:
        self.hub = hub
        self.tts = tts
        self.approvals = approvals
        self.provider_name = config.llm.provider
        self.model = config.llm.model
        self.job_id = ""

    def set_model(self, provider: str | None, model: str | None) -> None:
        if provider:
            self.provider_name = provider
        if model:
            self.model = model

    async def _direct_reply(self, text: str) -> None:
        overlay.set_text("assistant", text)
        await self.hub.broadcast({"type": "token", "text": text})
        db.add_message("assistant", text)
        await self.hub.broadcast(
            {
                "type": "done",
                "text": text,
                "provider": self.provider_name,
                "model": self.model,
            }
        )
        await self.tts.feed(text)
        await self.tts.flush()
        if not self.tts.is_busy:
            await self.hub.set_state("idle")

    async def _respond_media_intent(self, intent: MediaIntent) -> None:
        """Execute an unambiguous media request without involving the LLM."""
        if intent.action == "clarify":
            await self._direct_reply(intent.query or "What should I play?")
            return
        if intent.action == "status":
            text = media_status()
            if text == "Nothing is playing right now." and last_media_query():
                text += (
                    f" The last track I tried was '{last_media_query()}'. "
                    "Say 'play it again' to retry."
                )
            await self._direct_reply(text)
            return
        if intent.action == "control":
            call = ToolCall(
                id=f"call_{time.time_ns()}",
                name="media_control",
                arguments={"action": intent.control or "play-pause"},
            )
        elif intent.action == "play":
            arguments: dict = {
                "query": intent.query,
                "audio_only": intent.audio_only,
            }
            if intent.count > 1:
                arguments["count"] = intent.count
            call = ToolCall(
                id=f"call_{time.time_ns()}",
                name="play_youtube",
                arguments=arguments,
            )
        elif intent.action == "playlist":
            arguments = {"name": intent.query}
            if intent.shuffle:
                arguments["shuffle"] = True
            call = ToolCall(
                id=f"call_{time.time_ns()}",
                name="play_playlist",
                arguments=arguments,
            )
        else:
            return

        await self.hub.broadcast(
            {
                "type": "tool_call",
                "id": call.id,
                "name": call.name,
                "arguments": call.arguments,
            }
        )
        job_kind = await self._tool_job(call)
        job_before = self._job_identity()
        result, ok = await execute(call, self.approvals)
        if ok and _TOOL_FAILURE.search(result):
            ok = False
        await self.hub.broadcast(
            {
                "type": "tool_result",
                "id": call.id,
                "name": call.name,
                "ok": ok,
                "result": result[:2000],
            }
        )
        if job_kind == "media":
            if ok:
                await self._broadcast_job()
            elif self._job_identity() != job_before:
                # The failed tool did not replace the active media job, so keep
                # the now-playing card instead of marking current playback as
                # failed. This happens when a playlist name is not found.
                await self._finish_job(
                    "error",
                    title=f"{call.name} failed",
                    detail=result[:160],
                )
        else:
            await self._finish_job(
                "done" if ok else "error",
                title=f"{call.name} finished" if ok else f"{call.name} failed",
                detail=result[:160],
            )
        await self._direct_reply(result)

    async def _respond_ui_close(self) -> None:
        """Close the live document/file panels instead of inventing a file."""
        await self.hub.broadcast({"type": "close_panels"})
        await self._direct_reply(
            "Closed the document and file panels. You're back on the main page."
        )

    def _job_identity(self) -> str:
        return str((overlay.job_snapshot() or {}).get("id") or "")

    async def _broadcast_job(self) -> None:
        job = overlay.job_snapshot()
        if job:
            self.job_id = str(job.get("id") or self.job_id)
        await self.hub.broadcast({"type": "job", "job": job})
        await self.hub.broadcast(
            {
                "type": "task",
                "text": str((job or {}).get("title") or ""),
                "kind": str((job or {}).get("kind") or "chat"),
                "status": str((job or {}).get("status") or ""),
                "detail": str((job or {}).get("detail") or ""),
            }
        )

    async def _start_job(self, kind: str, title: str, detail: str = "") -> None:
        self.job_id = f"{kind}-{time.time_ns()}"
        overlay.set_job(
            job_id=self.job_id,
            kind=kind,
            title=title,
            detail=detail,
            status="running",
        )
        await self._broadcast_job()

    async def _update_job(self, **fields) -> None:
        if not self.job_id:
            return
        overlay.update_job(job_id=self.job_id, **fields)
        await self._broadcast_job()

    async def _finish_job(
        self,
        status: str = "done",
        *,
        title: str | None = None,
        detail: str | None = None,
    ) -> None:
        if not self.job_id:
            return
        overlay.finish_job(
            status,
            job_id=self.job_id,
            title=title,
            detail=detail,
        )
        await self._broadcast_job()

    async def _tool_job(self, call) -> str | None:
        """Set a human-readable job before a tool runs.

        Returns the job kind so the caller can decide whether the generic tool
        completion should end it. ``play_youtube`` and ``media_control`` own
        their own media job lifecycle inside tools.py.
        """
        name = str(getattr(call, "name", "") or "")
        args = getattr(call, "arguments", {}) or {}
        if name in {"play_youtube", "media_control", "play_playlist"}:
            return "media"
        if name == "media_status":
            await self._start_job("media", "Checking media", "")
            return "tool"
        if name in {
            "research_report",
            "web_search",
            "fetch_url",
        }:
            target = str(args.get("topic") or args.get("query") or args.get("url") or "").strip()
            await self._start_job("research", f"Researching {target[:80]}" if target else "Researching", target)
            return "research"
        if name == "delegate_task":
            role = str(args.get("agent") or args.get("role") or "specialist").strip()
            task = str(args.get("task") or "").strip()
            await self._start_job("tool", f"Delegating to the {role} agent", task[:180])
            return "tool"
        if name in {"app_task", "mouse_click", "scroll"}:
            target = str(args.get("app") or args.get("window") or args.get("name") or "").strip()
            await self._start_job("task", "Automating app", target or "Desktop app")
            return "task"
        if name in {"read_data", "query_sqlite"}:
            path = str(args.get("path") or "").strip()
            await self._start_job("file", "Reading data", path or "Local data")
            return "file"
        if name in {"create_document"}:
            title = str(args.get("title") or "Document").strip()
            await self._start_job("document", f"Writing {title[:80]}", title)
            return "document"
        if name in {"create_playlist", "add_to_playlist", "list_playlists", "delete_playlist"}:
            playlist = str(args.get("name") or "").strip()
            await self._start_job("task", f"Managing playlist", playlist)
            return "task"
        if name == "run_command":
            command = " ".join(str(args.get("command") or "").split())[:150]
            await self._start_job("command", "Running command", command or "Shell command")
            return "command"
        if name in {"write_file", "edit_file", "append_file", "undo_file_change"}:
            path = str(args.get("path") or args.get("file") or "").strip()
            await self._start_job("file", "Editing file", path or "File")
            return "file"
        if name in {"read_file", "list_dir", "search_files"}:
            path = str(args.get("path") or args.get("query") or "").strip()
            await self._start_job("file", "Reading files", path or "File system")
            return "file"
        if name in {"open_app", "open_path", "screenshot"}:
            target = str(args.get("app") or args.get("path") or args.get("query") or "").strip()
            await self._start_job("task", f"Running {name}", target)
            return "task"
        if name in {"set_volume", "set_brightness"}:
            await self._start_job("task", f"Adjusting {name.replace('set_', '')}", "")
            return "task"
        if name in {"notify"}:
            return None
        await self._start_job("tool", f"Using {name}", "")
        return "tool"

    async def _respond_research(self, user_text: str, history: list[dict]) -> None:
        service = get_research_service()
        topic = extract_topic(user_text)
        fmt = extract_format(user_text)
        path = extract_path(user_text) or None
        if service is None:
            await self._finish_job("error", title="Research unavailable", detail="No research service")
            await self.hub.broadcast(
                {"type": "error", "message": "The research service is not ready yet."}
            )
            await self.hub.set_state("idle")
            return
        try:
            result = await service.run(
                topic,
                fmt=fmt,
                path=path,
                max_sources=5,
                history=history,
                job_id=self.job_id,
                title=f"Research report: {topic}",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._finish_job("error", title="Research failed", detail=str(exc)[:160])
            await self.hub.broadcast(
                {"type": "error", "message": f"Research failed: {type(exc).__name__}: {exc}"}
            )
            await self.hub.set_state("idle")
            return

        binary_failed = (
            result.export_error
            and result.plan.format in {"docx", "pdf", "odt", "rtf"}
            and result.exported is None
        )
        if binary_failed:
            confirmation = (
                f"I finished the research report on {topic} and saved the editable Markdown "
                f"source to {display_path(result.plan.source_path)}, but I couldn't export "
                f"a {result.plan.format.upper()} file."
            )
            if result.export_error:
                confirmation += " " + result.export_error
        else:
            confirmation = (
                f"I finished the research report on {topic} and saved it to "
                f"{display_path(result.final_path)}."
            )
        if result.summary:
            confirmation += " " + result.summary
        if len(confirmation) > 700:
            confirmation = confirmation[:699].rsplit(" ", 1)[0] + "…"

        final = result.final_path
        await self._finish_job(
            "done",
            title="Research report ready",
            detail=display_path(final),
        )
        overlay.set_text("assistant", confirmation)
        await self.hub.broadcast({"type": "token", "text": confirmation})
        db.add_message("assistant", confirmation)
        await self.hub.broadcast(
            {
                "type": "done",
                "text": confirmation,
                "provider": self.provider_name,
                "model": self.model,
            }
        )
        await self.tts.feed(confirmation)
        await self.tts.flush()
        if not self.tts.is_busy:
            await self.hub.set_state("idle")

    async def _respond_data_report(self, user_text: str, history: list[dict]) -> None:
        service = get_research_service()
        path = extract_data_path(user_text)
        # "Analyse this CSV and save report.pdf" names an output, not a source.
        if path and re.search(
            r"(?i)\b(?:this|the|my|attached)\s+"
            r"(?:csv|tsv|json|database|dataset|spreadsheet|data)\b",
            user_text,
        ) and Path(path).suffix.lower() in {".pdf", ".docx", ".odt", ".rtf", ".md", ".txt"}:
            path = ""
        if service is None:
            await self._finish_job(
                "error", title="Data report unavailable", detail="No research service"
            )
            await self.hub.broadcast(
                {"type": "error", "message": "The data report service is not ready yet."}
            )
            await self.hub.set_state("idle")
            return
        if not path:
            await self._finish_job(
                "done",
                title="Data file needed",
                detail="No local data file in the request",
            )
            await self._direct_reply(
                "Which file should I analyse? Give me the path or filename, for example "
                "~/Documents/sales.csv."
            )
            return
        fmt = extract_format(user_text)
        try:
            result = await service.run_local_data(
                Path(path),
                user_text,
                fmt=fmt,
                history=history,
                job_id=self.job_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._finish_job(
                "error", title="Data report failed", detail=str(exc)[:160]
            )
            await self.hub.broadcast(
                {
                    "type": "error",
                    "message": f"Data report failed: {type(exc).__name__}: {exc}",
                }
            )
            await self.hub.set_state("idle")
            return

        binary_failed = (
            result.export_error
            and result.plan.format in {"docx", "pdf", "odt", "rtf"}
            and result.exported is None
        )
        if binary_failed:
            confirmation = (
                f"I analysed {Path(path).name} and saved the editable Markdown source to "
                f"{display_path(result.plan.source_path)}, but I couldn't export a "
                f"{result.plan.format.upper()} file."
            )
            if result.export_error:
                confirmation += " " + result.export_error
        else:
            confirmation = (
                f"I analysed {Path(path).name} and saved the report to "
                f"{display_path(result.final_path)}."
            )
        if result.summary:
            confirmation += " " + result.summary
        if len(confirmation) > 700:
            confirmation = confirmation[:699].rsplit(" ", 1)[0] + "…"

        await self._finish_job(
            "done",
            title="Data report ready",
            detail=display_path(result.final_path),
        )
        overlay.set_text("assistant", confirmation)
        await self.hub.broadcast({"type": "token", "text": confirmation})
        db.add_message("assistant", confirmation)
        await self.hub.broadcast(
            {
                "type": "done",
                "text": confirmation,
                "provider": self.provider_name,
                "model": self.model,
            }
        )
        await self.tts.feed(confirmation)
        await self.tts.flush()
        if not self.tts.is_busy:
            await self.hub.set_state("idle")

    async def _respond_document(self, user_text: str, history: list[dict]) -> None:
        try:
            plan = plan_document(user_text)
        except Exception as exc:
            await self.hub.broadcast({"type": "error", "message": f"Document setup failed: {exc}"})
            await self.hub.set_state("idle")
            return

        task = f"Writing {plan.title}"
        await self._start_job("document", task, plan.title)
        if plan.note:
            await self.hub.broadcast({"type": "info", "message": plan.note})
        await self.hub.broadcast(plan.start_payload())
        provider = get_provider(self.provider_name)
        messages = [
            {"role": "system", "content": document_system_prompt(plan)},
            *history[-8:],
            {"role": "user", "content": user_text},
        ]
        content = ""
        try:
            async for chunk in provider.stream_chat(
                model=self.model,
                messages=messages,
                tools=None,
                temperature=0.45,
                max_tokens=int(config.llm.get("document_max_output_tokens", 4096)),
            ):
                if not chunk.text:
                    continue
                content += chunk.text
                await self.hub.broadcast(
                    {"type": "document_token", "id": plan.id, "text": chunk.text}
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.hub.broadcast(
                {"type": "document_error", "id": plan.id, "message": str(exc)}
            )
            await self.hub.broadcast({"type": "error", "message": f"Document writing failed: {exc}"})
            await self.hub.set_state("idle")
            return

        content = clean_document_text(content)
        if not content.strip():
            await self.hub.broadcast(
                {"type": "document_error", "id": plan.id, "message": "The model returned an empty document."}
            )
            await self.hub.set_state("idle")
            return

        exported, error = await save_document(plan, content)
        final = exported or plan.source_path
        await self.hub.broadcast(
            {
                "type": "document_done",
                "id": plan.id,
                "content": content,
                "path": str(plan.source_path),
                "display": display_path(plan.source_path),
                "final_path": str(final),
                "final_display": display_path(final),
                "format": plan.format,
                "exported": exported is not None and exported != plan.source_path,
                "note": plan.note,
                "error": error,
            }
        )
        if exported is None and plan.format in {"docx", "pdf", "odt", "rtf"}:
            confirmation = (
                f"I wrote {plan.title} to {display_path(plan.source_path)} as editable text, "
                f"but couldn't export a {plan.format.upper()} file."
            )
            if error:
                confirmation += " " + error
        else:
            confirmation = f"I wrote {plan.title} to {display_path(final)}."
        await self._finish_job("done", title=f"Finished writing {plan.title}", detail=display_path(final))
        overlay.set_text("assistant", confirmation)
        await self.hub.broadcast({"type": "token", "text": confirmation})
        db.add_message("assistant", confirmation)
        await self.hub.broadcast(
            {
                "type": "done",
                "text": confirmation,
                "provider": self.provider_name,
                "model": self.model,
            }
        )
        await self.tts.feed(confirmation)
        await self.tts.flush()
        if not self.tts.is_busy:
            await self.hub.set_state("idle")

    async def respond(self, user_text: str) -> None:
        original_text = user_text
        grant_message, remaining = await access.handle_user_command(user_text)
        provider = get_provider(self.provider_name)
        history = clean_history(db.recent_messages(12), set(REGISTRY))
        db.add_message("user", original_text)
        if grant_message:
            if remaining:
                await self.hub.broadcast({"type": "info", "message": grant_message})
                user_text = remaining
            else:
                await self._direct_reply(grant_message)
                return

        await self.hub.set_state("thinking")
        # Small local models often answer media/UI follow-ups with text instead
        # of calling a tool. Route the unambiguous cases deterministically so a
        # request like "play the song" always reaches mpv, and "exit the report"
        # closes the panel instead of creating a file named exit.
        if _UI_CLOSE.search(user_text):
            await self._respond_ui_close()
            return
        media_intent = classify_media_request(
            user_text,
            history,
            last_query=last_media_query(),
            media_active=media_is_active(),
        )
        if media_intent is not None:
            await self._respond_media_intent(media_intent)
            return
        delegation_turn = is_delegation_request(user_text)
        research_turn = is_research_request(user_text) and not delegation_turn
        data_turn = is_local_data_request(user_text) and not delegation_turn
        data_report_turn = bool(
            data_turn
            and (
                is_document_request(user_text)
                or re.search(
                    r"(?i)\b(?:report|document|pdf|docx|odt|rtf|markdown)\b",
                    user_text,
                )
            )
        )
        document_turn = (
            False
            if delegation_turn or research_turn or data_turn
            else is_document_request(user_text)
        )
        if research_turn:
            topic = extract_topic(user_text)
            await self._start_job(
                "research",
                f"Researching {topic[:80]}" if topic else "Researching your question",
                user_text[:180],
            )
            await self._respond_research(user_text, history)
            return
        if data_report_turn:
            await self._start_job("document", "Analysing local data", user_text[:180])
            await self._respond_data_report(user_text, history)
            return
        if data_turn:
            await self._start_job("file", "Reading local data", user_text[:180])
        else:
            await self._start_job(
                "document" if document_turn else "chat",
                (
                    f"Writing {user_text[:80]}"
                    if document_turn
                    else "Delegating to a specialist"
                    if delegation_turn
                    else "Thinking about your request"
                ),
                user_text[:180],
            )
        if document_turn:
            await self._respond_document(user_text, history)
            return

        allowed_names = (
            {name for name in DATA_TOOL_ALLOW if name in REGISTRY}
            if data_turn
            else None
        )
        tools_enabled = bool(
            data_turn or delegation_turn or needs_tools(user_text, history)
        )
        messages: list[dict] = [
            {
                "role": "system",
                "content": system_prompt(
                    user_text,
                    data_turn=data_turn,
                    allowed_names=allowed_names,
                    tools_enabled=tools_enabled,
                ),
            },
            *history,
            {"role": "user", "content": user_text},
        ]
        tools = tools_schema(allowed_names) if tools_enabled else None

        final_text = ""
        executed_ok = False
        for round_index in range(max(1, int(config.llm.max_tool_rounds))):
            round_text = ""
            calls = []
            try:
                async for chunk in provider.stream_chat(
                    model=self.model,
                    messages=messages,
                    tools=tools,
                    temperature=float(config.llm.temperature),
                ):
                    if chunk.text:
                        round_text += chunk.text
                        overlay.set_text("assistant", round_text.strip(), force=False)
                        await self.hub.broadcast({"type": "token", "text": chunk.text})
                        await self.tts.feed(chunk.text)
                    if chunk.tool_calls:
                        calls.extend(chunk.tool_calls)
            except Exception as exc:
                await self._finish_job("error", title="Request failed", detail=str(exc)[:160])
                await self.hub.broadcast({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
                await self.hub.set_state("idle")
                return

            if not calls:
                if tools_enabled:
                    # Small local models sometimes print the tool call as JSON
                    # instead of using the native tool_calls field. Recover it
                    # so the action still runs and the raw JSON is not spoken.
                    recovered = extract_text_tool_call(
                        round_text,
                        set(REGISTRY) if allowed_names is None else allowed_names,
                    )
                    if recovered:
                        log.info("Recovered text tool call: %s", recovered.call.name)
                        calls = [recovered.call]
                        round_text = recovered.text
                else:
                    # Tools are deliberately off for this conversational turn.
                    # Never speak or store raw tool-call JSON if the model
                    # disobeys and prints it anyway.
                    recovered = extract_text_tool_call(round_text, set(REGISTRY))
                    if recovered:
                        round_text = recovered.text

            final_text = round_text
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
                if call.name == "play_youtube":
                    call = _normalize_media_call(call, user_text)
                await self.hub.broadcast(
                    {
                        "type": "tool_call",
                        "id": call.id,
                        "name": call.name,
                        "arguments": call.arguments,
                    }
                )
                job_kind = await self._tool_job(call)
                job_before = self._job_identity()
                result, ok = await execute(
                    call, self.approvals, allowed=allowed_names
                )
                if ok and not _TOOL_FAILURE.search(result):
                    executed_ok = True
                await self.hub.broadcast(
                    {
                        "type": "tool_result",
                        "id": call.id,
                        "name": call.name,
                        "ok": ok,
                        "result": result[:2000],
                    }
                )
                if job_kind == "media":
                    # play_youtube/media_control manage the media job themselves.
                    if ok and not _TOOL_FAILURE.search(result):
                        await self._broadcast_job()
                    elif self._job_identity() != job_before:
                        await self._finish_job(
                            "error",
                            title=f"{call.name} failed",
                            detail=result[:160],
                        )
                else:
                    await self._finish_job(
                        "done" if ok else "error",
                        title=f"{call.name} finished" if ok else f"{call.name} failed",
                        detail=result[:160],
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

        if tools_enabled and not executed_ok and _ACTION_CLAIM.search(final_text):
            log.warning("Unsupported action claim replaced: %s", final_text[:300])
            final_text = "I didn't actually perform that action. Please try again."

        if not final_text.strip():
            final_text = (
                "Done." if tools_enabled else "I'm here. Could you say that again?"
            )
        if final_text.strip():
            overlay.set_text("assistant", final_text.strip())
            db.add_message("assistant", final_text.strip())
        job = overlay.job_snapshot() or {}
        if job.get("kind") == "media" and job.get("status") in {"playing", "paused"}:
            # Playback is an ongoing job; the media monitor will finish it when
            # mpv stops. Do not collapse it just because the chat turn ended.
            await self._broadcast_job()
        else:
            await self._finish_job("done", title="Done", detail=final_text.strip()[:160])
        await self.hub.broadcast(
            {"type": "done", "text": final_text.strip(), "provider": self.provider_name, "model": self.model}
        )
        await self.tts.flush()
        if not self.tts.is_busy:
            await self.hub.set_state("idle")


class ChatManager:
    """Serialise chats and allow barge-in cancellation."""

    def __init__(self, agent: Agent, hub: Hub, tts: TTS) -> None:
        self.agent = agent
        self.hub = hub
        self.tts = tts
        self.task: asyncio.Task | None = None
        self.continuous = False
        self.on_turn_done: Callable[[], Awaitable[None]] | None = None
        self.on_before_submit: Callable[[], Awaitable[None]] | None = None
        self._clear_job_task: asyncio.Task | None = None

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    async def submit(self, text: str, provider: str | None = None, model: str | None = None) -> None:
        text = text.strip()
        if not text:
            return
        if self.on_before_submit:
            # A typed message should not leave continuous listening running
            # underneath the reply (it would capture Jarvis's own TTS).
            await self.on_before_submit()
        if self.busy:
            # A new request is an explicit barge-in: drop the old turn.
            await self.stop()
        if provider and provider != self.agent.provider_name:
            await self.hub.broadcast(
                {
                    "type": "models_active",
                    "provider": provider,
                    "model": model or self.agent.model,
                }
            )
        self.agent.set_model(provider, model)
        self.task = asyncio.create_task(self._run(text))

    async def _run(self, text: str) -> None:
        completed = False
        timeout = float(config.get("llm", {}).get("turn_timeout_seconds", 240) or 0)
        try:
            if timeout > 0:
                await asyncio.wait_for(self.agent.respond(text), timeout=timeout)
            else:
                await self.agent.respond(text)
            completed = True
        except asyncio.TimeoutError:
            await self.tts.stop()
            await self.agent.approvals.cancel_all()
            await self.agent._finish_job(
                "error",
                title="Request timed out",
                detail=f"No response after {int(timeout)} seconds",
            )
            await self.hub.broadcast(
                {
                    "type": "error",
                    "message": f"Request timed out after {int(timeout)} seconds. Press Copilot to try again.",
                }
            )
            await self.hub.set_state("idle")
        except asyncio.CancelledError:
            await self.agent._finish_job("stopped", title="Stopped", detail="")
            await self.hub.broadcast({"type": "info", "message": "Stopped."})
            await self.hub.set_state("idle")
            raise
        except Exception as exc:
            await self.agent._finish_job("error", title="Request failed", detail=str(exc)[:160])
            await self.hub.broadcast({"type": "error", "message": str(exc)})
            await self.hub.set_state("idle")
        finally:
            # Continuous mode should re-arm the mic after Jarvis finishes the
            # reply. Wait for this task to be done first, otherwise busy checks
            # would reject the new capture.
            if completed and self.on_turn_done:
                asyncio.get_running_loop().call_later(
                    0.15,
                    lambda: asyncio.ensure_future(self.on_turn_done()),
                )

    def set_continuous(self, enabled: bool) -> None:
        self.continuous = bool(enabled)
        log.info("continuous conversation = %s", self.continuous)

    async def toggle_continuous(self) -> bool:
        self.continuous = not self.continuous
        log.info("toggle_continuous -> %s", self.continuous)
        await self.hub.broadcast({"type": "continuous", "enabled": self.continuous})
        await self.hub.broadcast(
            {
                "type": "info",
                "message": (
                    "Continuous conversation on. Jarvis will listen again after each reply."
                    if self.continuous
                    else "Continuous conversation off."
                ),
            }
        )
        return self.continuous

    async def stop(self) -> None:
        await self.tts.stop()
        await self.agent.approvals.cancel_all()
        if self.busy and self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        self.task = None
        await self.agent._finish_job("stopped", title="Stopped", detail="")
        await self.hub.broadcast({"type": "stopped"})
        await self.hub.set_state("idle")
