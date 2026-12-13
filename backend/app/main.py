from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .access import access, display_path
from .agent import Agent, ChatManager
from .agents import Orchestrator, SubAgentRunner, list_roles, set_orchestrator
from .approvals import Approvals
from .config import ROOT, config, resolve_path
from .db import db
from .hotkeys import Hotkeys
from .hub import Hub
from .overlay import overlay
from .providers import PROVIDERS
from .research import ResearchService, set_research_service
from .tools import REGISTRY, _unified_diff, media_is_active, set_media_hooks
from .voice.mic import Microphone
from .voice.stt import STT
from .voice.tts import TTS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("jarvis")

hub = Hub()
approvals = Approvals(hub, timeout=float(config.tools.approval_timeout_seconds))
stt = STT(hub)
tts = TTS(hub)
mic = Microphone(stt, hub)
agent = Agent(hub, tts, approvals)
chat = ChatManager(agent, hub, tts)
research_service = ResearchService(hub, agent)
set_research_service(research_service)
orchestrator = Orchestrator(SubAgentRunner(hub, approvals, agent))
set_orchestrator(orchestrator)


async def on_voice_text(text: str, language: str) -> None:
    await chat.submit(text)


async def on_voice_idle() -> None:
    if not chat.continuous or media_is_active():
        return
    if mic.recording or mic._busy or chat.busy:
        return
    if hub.state != "idle":
        return
    # Give the UI/TTS a moment to settle before re-arming the mic.
    await asyncio.sleep(0.35)
    if (
        not chat.continuous
        or media_is_active()
        or mic.recording
        or mic._busy
        or chat.busy
        or hub.state != "idle"
    ):
        return
    await mic.start()


mic.on_final = on_voice_text
mic.on_idle = on_voice_idle


ptt_generation = 0


async def hotkey_ptt_start() -> None:
    # A Copilot hotkey chord can arrive while this coroutine is still stopping
    # speech or a previous chat turn. The generation token prevents a cancelled
    # PTT from starting the microphone after the chord already ran.
    global ptt_generation
    token = ptt_generation
    if tts.speaking:
        await tts.stop()
    if token != ptt_generation:
        return
    if chat.busy:
        await chat.stop()
    if token != ptt_generation:
        return
    await mic.start()


async def hotkey_ptt_stop() -> None:
    await mic.stop()


async def hotkey_ptt_cancel() -> None:
    """Discard a PTT capture that turned out to be a continuous-mode combo."""
    global ptt_generation
    ptt_generation += 1
    if mic.recording:
        await mic.cancel()


async def maybe_start_continuous() -> None:
    if not chat.continuous or media_is_active():
        return
    if mic.recording or mic._busy or chat.busy or hub.state != "idle":
        return
    await mic.start()


async def on_media_start() -> None:
    """Never listen to Jarvis's own music through continuous mode."""
    if mic.recording:
        await mic.cancel()


set_media_hooks(on_start=on_media_start, on_idle=maybe_start_continuous)
tts.on_idle = maybe_start_continuous
chat.on_turn_done = maybe_start_continuous


async def cancel_listening_before_submit() -> None:
    if mic.recording:
        await mic.cancel()


chat.on_before_submit = cancel_listening_before_submit


async def hotkey_toggle_continuous() -> None:
    await chat.toggle_continuous()
    if chat.continuous:
        await maybe_start_continuous()
    elif mic.recording:
        # Stop the capture immediately. Sending a toggle-off press through STT
        # would delay the toggle by several seconds on CPU Whisper.
        await mic.cancel()


async def hotkey_toggle_overlay() -> None:
    hidden = overlay.toggle_hidden()
    log.info("Overlay %s", "hidden" if hidden else "shown")


hotkeys = Hotkeys(
    on_ptt_start=hotkey_ptt_start,
    on_ptt_stop=hotkey_ptt_stop,
    on_ptt_cancel=hotkey_ptt_cancel,
    on_continuous_toggle=hotkey_toggle_continuous,
    on_overlay_toggle=hotkey_toggle_overlay,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    hub.bind_loop(loop)
    access.bind(hub)
    await tts.start()
    asyncio.create_task(stt.load())
    if bool(config.get("hotkeys", {}).get("enabled", True)):
        if hotkeys.start(loop):
            log.info(
                "Global hotkeys ready: Copilot = push-to-talk, "
                "Copilot+Right Shift = continuous, Copilot+H = show/hide overlay; "
                "Right Alt is reserved for the server start/stop chords"
            )
        else:
            log.warning("Global hotkeys unavailable: %s", hotkeys.error)
    log.info("Jarvis backend ready on http://%s:%s", config.server.host, config.server.port)
    yield
    hotkeys.stop()
    await chat.stop()
    await hub.set_state("idle")


app = FastAPI(title="Jarvis", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------


@app.get("/api/health")
async def health():
    results = await asyncio.gather(*(p.healthy() for p in PROVIDERS.values()))
    return {
        "ok": True,
        "providers": {name: ok for name, ok in zip(PROVIDERS, results)},
        "stt": stt.state,
        "tts": "ready" if tts.enabled else "disabled",
        "mic": mic.recording,
        "state": hub.state,
        "continuous": chat.continuous,
        "hotkeys": hotkeys.running,
    }


@app.get("/api/overlay")
async def overlay_state():
    return {"hidden": overlay.hidden_snapshot()}


@app.post("/api/overlay/toggle")
async def toggle_overlay():
    return {"hidden": overlay.toggle_hidden()}


@app.get("/api/models")
async def models():
    results = await asyncio.gather(*(p.list_models() for p in PROVIDERS.values()))
    return {
        "providers": {name: items for name, items in zip(PROVIDERS, results)},
        "active": {"provider": agent.provider_name, "model": agent.model},
    }


@app.get("/api/config")
async def public_config():
    return {
        "provider": agent.provider_name,
        "model": agent.model,
        "stt_model": config.stt.model,
        "stt_language": config.stt.language,
        "tts": {
            "enabled": tts.enabled,
            "en_voice": resolve_path(config.tts.en_voice).name,
            "ta_voice": resolve_path(config.tts.ta_voice).name,
            "en_ready": resolve_path(config.tts.en_voice).exists(),
            "ta_ready": resolve_path(config.tts.ta_voice).exists(),
        },
        "push_to_talk": config.keywords.push_to_talk,
        "continuous": chat.continuous,
        "hotkeys": {"enabled": hotkeys.running, "error": hotkeys.error},
        "tools": list(REGISTRY),
        "agents": list_roles(),
    }


@app.get("/api/agents")
async def agents_config():
    return {"agents": list_roles()}


@app.get("/api/access")
async def list_access():
    return {"grants": access.snapshot(), "file_events": access.recent_file_events(), "active_project": access.active_project()}


@app.post("/api/project")
async def set_project(payload: dict):
    try:
        path = payload.get("path")
        if not path:
            await access.clear_active_project()
            return {"ok": True, "active_project": None}
        project = await access.set_active_project(str(path))
        return {"ok": True, "active_project": str(project)}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.post("/api/access")
async def grant_access(payload: dict):
    try:
        grant = await access.grant(
            str(payload.get("path") or ""),
            mode=str(payload.get("mode") or "write"),
            source="api",
        )
        return {"ok": True, "grant": grant.as_dict()}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.delete("/api/access/{grant_id}")
async def revoke_access(grant_id: int):
    removed = await access.revoke(grant_id=grant_id)
    if not removed:
        return JSONResponse({"ok": False, "error": "No matching access grant."}, status_code=404)
    return {"ok": True, "revoked": [grant.as_dict() for grant in removed]}


# ---------------------------------------------------------------------------
# File browser / editor
# ---------------------------------------------------------------------------

MAX_EDIT_BYTES = 2_000_000
LIST_LIMIT = 500
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".cache", "dist",
    "build", "target", ".mypy_cache", ".pytest_cache", ".npm", ".cargo",
    ".rustup", "models",
}


def _file_info(path: Path) -> dict:
    try:
        stat = path.stat()
        size: int | None = stat.st_size
        modified: float | None = stat.st_mtime
    except OSError:
        size = None
        modified = None
    return {
        "name": path.name,
        "path": str(path),
        "display": display_path(path),
        "is_dir": path.is_dir(),
        "size": size,
        "modified": modified,
    }


def _browse_root(raw: str | None) -> Path:
    if raw:
        return access.safe_path(raw, kind="dir")
    active = access.active_project()
    if active:
        return access.safe_path(active, kind="dir")
    return access.safe_path(str(Path.home()), kind="dir")


@app.get("/api/files")
async def list_files(path: str | None = None):
    try:
        directory = _browse_root(path)
        entries: list[dict] = []
        truncated = False
        try:
            children = list(directory.iterdir())
        except OSError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        for child in sorted(children, key=lambda p: (not p.is_dir(), p.name.lower())):
            try:
                resolved = child.resolve()
            except OSError:
                resolved = child
            if access.is_secret(resolved):
                continue
            if resolved.is_dir() and resolved.name in SKIP_DIRS:
                continue
            if len(entries) >= LIST_LIMIT:
                truncated = True
                break
            entries.append(_file_info(resolved))
        parent = directory.parent if directory.parent != directory else None
        parent_allowed = bool(parent and access.is_allowed(parent, write=False))
        return {
            "ok": True,
            "path": str(directory),
            "display": display_path(directory),
            "parent": str(parent) if parent_allowed else None,
            "active_project": access.active_project(),
            "writable": access.is_allowed(directory, write=True),
            "entries": entries,
            "truncated": truncated,
        }
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.get("/api/file")
async def read_file(path: str):
    try:
        file = access.safe_path(path, kind="file")
        if not file.is_file():
            raise FileNotFoundError(f"{path} is not a file.")
        stat = file.stat()
        if stat.st_size > MAX_EDIT_BYTES:
            return JSONResponse(
                {"ok": False, "error": "File is too large to edit in the browser."},
                status_code=413,
            )
        raw = file.read_bytes()
        binary = b"\x00" in raw[:8192]
        content = "" if binary else raw.decode("utf-8", "replace")
        return {
            "ok": True,
            "path": str(file),
            "display": display_path(file),
            "content": content,
            "size": stat.st_size,
            "modified": stat.st_mtime,
            "binary": binary,
            "writable": access.is_allowed(file, write=True),
        }
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.put("/api/file")
async def save_file(payload: dict):
    try:
        raw_path = payload.get("path")
        if not raw_path:
            raise ValueError("path is required")
        if "content" not in payload:
            raise ValueError("content is required")
        text = str(payload.get("content") or "")
        if len(text.encode("utf-8")) > MAX_EDIT_BYTES:
            raise ValueError("content is too large")
        file = access.safe_path(str(raw_path), write=True)
        if file.exists() and file.is_dir():
            raise IsADirectoryError(f"{file} is a directory.")
        existed = file.exists()
        before = ""
        try:
            if existed and file.stat().st_size <= MAX_EDIT_BYTES:
                before = file.read_text(errors="replace")
        except OSError:
            before = ""
        file.parent.mkdir(parents=True, exist_ok=True)
        access.record_undo(file, existed, before)
        file.write_text(text)
        diff = _unified_diff(file, before, text)
        await access.file_event("write", file, f"{len(text)} characters (editor)", diff=diff)
        db.log_action(
            "file_editor_save",
            {"path": str(file)},
            True,
            "saved from the file browser",
            approved=True,
        )
        return {"ok": True, "path": str(file), "display": display_path(file), "diff": diff}
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.post("/api/undo")
async def undo_file_change():
    message = await access.undo_last()
    return {"ok": True, "message": message}


@app.get("/api/actions")
async def actions():
    import sqlite3

    conn = sqlite3.connect(db.path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT ts, tool, args, ok, result, approved FROM actions ORDER BY id DESC LIMIT 50"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


@app.post("/api/ptt/start")
async def ptt_start():
    if tts.speaking:
        await tts.stop()
    if chat.busy:
        await chat.stop()
    await mic.start()
    return {"recording": mic.recording}


@app.post("/api/ptt/stop")
async def ptt_stop():
    await mic.stop()
    return {"recording": mic.recording}


@app.get("/api/continuous")
async def get_continuous():
    return {"enabled": chat.continuous}


@app.post("/api/continuous")
async def set_continuous(payload: dict | None = None):
    enabled = bool((payload or {}).get("enabled", not chat.continuous))
    chat.set_continuous(enabled)
    await hub.broadcast({"type": "continuous", "enabled": chat.continuous})
    if chat.continuous:
        await maybe_start_continuous()
    elif mic.recording:
        await mic.cancel()
    return {"enabled": chat.continuous}


@app.post("/api/continuous/toggle")
async def toggle_continuous():
    enabled = await chat.toggle_continuous()
    if enabled:
        await maybe_start_continuous()
    elif mic.recording:
        await mic.cancel()
    return {"enabled": enabled}


@app.post("/api/stop")
async def stop():
    await chat.stop()
    return {"ok": True}


@app.post("/api/chat")
async def chat_endpoint(payload: dict):
    text = str(payload.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "text is required"}, status_code=400)
    if tts.speaking:
        await tts.stop()
    await chat.submit(text, payload.get("provider"), payload.get("model"))
    return {"ok": True}


@app.post("/api/approvals/{call_id}")
async def resolve_approval(call_id: str, payload: dict):
    approved = bool(payload.get("approved"))
    always = bool(payload.get("always"))
    ok = approvals.resolve(call_id, approved, always=always)
    await hub.broadcast(
        {
            "type": "approval_resolved",
            "id": call_id,
            "approved": approved,
            "always": always,
        }
    )
    return {"ok": ok}


@app.get("/api/approvals/remembered")
async def remembered_approvals():
    return {"items": approvals.always_snapshot()}


@app.delete("/api/approvals/remembered")
async def forget_remembered_approvals(key: str | None = None):
    return {"ok": True, "removed": approvals.forget_always(key)}


@app.delete("/api/messages")
async def clear_messages():
    db.clear_messages()
    await hub.broadcast({"type": "cleared"})
    return {"ok": True}


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------


async def send_ready(ws: WebSocket) -> None:
    await hub.send(
        ws,
        {
            "type": "ready",
            "provider": agent.provider_name,
            "model": agent.model,
            "stt": stt.state,
            "tts": "ready" if tts.enabled else "disabled",
            "push_to_talk": config.keywords.push_to_talk,
            "continuous": chat.continuous,
            "hotkeys": {"enabled": hotkeys.running, "error": hotkeys.error},
            "job": overlay.job_snapshot(),
            "approval": overlay.approval_snapshot(),
            "grants": access.snapshot(),
            "file_events": access.recent_file_events(),
            "active_project": access.active_project(),
        },
    )
    asyncio.create_task(push_models())


async def push_models() -> None:
    data = await models()
    await hub.broadcast({"type": "models", **data})


@app.websocket("/ws")
async def websocket(ws: WebSocket):
    await hub.connect(ws)
    await send_ready(ws)
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            kind = msg.get("type")
            if kind == "chat":
                text = str(msg.get("text") or "").strip()
                if text:
                    if tts.speaking:
                        await tts.stop()
                    await chat.submit(text, msg.get("provider"), msg.get("model"))
            elif kind == "ptt_start":
                if tts.speaking:
                    await tts.stop()
                if chat.busy:
                    await chat.stop()
                await mic.start()
            elif kind == "ptt_stop":
                await mic.stop()
            elif kind == "continuous_set":
                chat.set_continuous(bool(msg.get("enabled")))
                await hub.broadcast({"type": "continuous", "enabled": chat.continuous})
                if chat.continuous:
                    await maybe_start_continuous()
                elif mic.recording:
                    await mic.cancel()
            elif kind == "continuous_toggle":
                await chat.toggle_continuous()
                if chat.continuous:
                    await maybe_start_continuous()
                elif mic.recording:
                    await mic.cancel()
            elif kind == "stop":
                await chat.stop()
            elif kind == "stop_speaking":
                await tts.stop()
                await hub.set_state("idle")
            elif kind == "grant_access":
                try:
                    await access.grant(
                        str(msg.get("path") or ""),
                        mode=str(msg.get("mode") or "write"),
                        source="ui",
                    )
                except Exception as exc:
                    await hub.send(ws, {"type": "error", "message": str(exc)})
            elif kind == "revoke_access":
                try:
                    grant_id = msg.get("id")
                    await access.revoke(
                        grant_id=int(grant_id) if grant_id is not None else None,
                        path=str(msg["path"]) if msg.get("path") else None,
                    )
                except Exception as exc:
                    await hub.send(ws, {"type": "error", "message": str(exc)})
            elif kind == "set_project":
                try:
                    path = msg.get("path")
                    if not path:
                        await access.clear_active_project()
                    else:
                        await access.set_active_project(str(path))
                except Exception as exc:
                    await hub.send(ws, {"type": "error", "message": str(exc)})
            elif kind == "approval":
                approved = bool(msg.get("approved"))
                always = bool(msg.get("always"))
                approvals.resolve(str(msg.get("id")), approved, always=always)
                await hub.broadcast(
                    {
                        "type": "approval_resolved",
                        "id": msg.get("id"),
                        "approved": approved,
                        "always": always,
                    }
                )
            elif kind == "set_model":
                agent.set_model(msg.get("provider"), msg.get("model"))
                await hub.broadcast(
                    {"type": "models_active", "provider": agent.provider_name, "model": agent.model}
                )
            elif kind == "clear":
                db.clear_messages()
                await hub.broadcast({"type": "cleared"})
            elif kind == "refresh_models":
                asyncio.create_task(push_models())
            elif kind == "ping":
                await hub.send(ws, {"type": "pong"})
    except WebSocketDisconnect:
        hub.disconnect(ws)
    except Exception as exc:
        log.warning("websocket error: %s", exc)
        hub.disconnect(ws)


# ---------------------------------------------------------------------------
# Static UI (production build)
# ---------------------------------------------------------------------------

UI_DIST = ROOT / "ui" / "dist"
if (UI_DIST / "index.html").exists():
    app.mount("/", StaticFiles(directory=UI_DIST, html=True), name="ui")
