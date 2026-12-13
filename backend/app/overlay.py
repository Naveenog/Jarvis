from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path


def overlay_path() -> Path:
    """The runtime file the Quickshell overlay watches."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "jarvis-overlay.json"
    return Path("/tmp") / "jarvis-overlay.json"


class Overlay:
    """Publish the current voice state for the desktop overlay.

    The web UI gets WebSocket events, but the overlay is a separate Quickshell
    process, so it watches a tiny JSON file in the runtime directory. Writes are
    in-place (not atomic renames) to keep the inotify watch on the same inode.

    Besides the voice state, the overlay carries one optional job. A job is the
    thing Jarvis is currently doing for the user (writing a document, running a
    command, playing media, or a normal chat turn). Keeping it separate from the
    short-lived ``thinking`` state lets the popup stay visible until the job is
    actually finished, then show a brief completion toast.
    """

    def __init__(self) -> None:
        self.path = overlay_path()
        self._lock = threading.Lock()
        self._state = "idle"
        self._level = 0.0
        self._role = ""
        self._text = ""
        self._task = ""
        self._task_kind = ""
        self._job: dict | None = None
        self._approval: dict | None = None
        self._hidden = False
        self._updated = time.time()
        self._last_write = 0.0
        self._write()

    def _payload(self) -> dict:
        return {
            "state": self._state,
            "level": round(self._level, 3),
            "role": self._role,
            "text": self._text,
            "task": self._task,
            "task_kind": self._task_kind,
            "job": dict(self._job) if self._job else None,
            "approval": dict(self._approval) if self._approval else None,
            "hidden": self._hidden,
            "updated": round(self._updated, 3),
        }

    def _write(self, force: bool = True) -> None:
        now = time.time()
        if not force and now - self._last_write < 0.08:
            return
        self._last_write = now
        payload = json.dumps(self._payload(), ensure_ascii=False, separators=(",", ":"))
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(payload + "\n", encoding="utf-8")
        except OSError:
            pass

    def update(
        self,
        *,
        state: str | None = None,
        level: float | None = None,
        role: str | None = None,
        text: str | None = None,
        task: str | None = None,
        task_kind: str | None = None,
        force: bool = True,
    ) -> None:
        with self._lock:
            changed = False
            if state is not None and state != self._state:
                self._state = state
                changed = True
            if level is not None:
                value = max(0.0, min(1.0, float(level)))
                if abs(value - self._level) >= 0.005:
                    self._level = value
                    changed = True
            if role is not None and role != self._role:
                self._role = role
                changed = True
            if text is not None:
                value = " ".join(str(text).split())
                if value != self._text:
                    self._text = value
                    changed = True
            if task is not None:
                value = " ".join(str(task).split())[:220]
                if value != self._task:
                    self._task = value
                    changed = True
            if task_kind is not None and task_kind != self._task_kind:
                self._task_kind = task_kind
                changed = True
            if changed or force:
                self._updated = time.time()
                self._write(force=force)

    def set_state(self, state: str) -> None:
        self.update(state=state)

    def set_hidden(self, hidden: bool) -> bool:
        """Show or hide the overlay until the user toggles it again."""
        with self._lock:
            value = bool(hidden)
            if value != self._hidden:
                self._hidden = value
                self._updated = time.time()
                self._write(force=True)
            return self._hidden

    def toggle_hidden(self) -> bool:
        """Flip the manual overlay visibility and return the new hidden state."""
        with self._lock:
            self._hidden = not self._hidden
            self._updated = time.time()
            self._write(force=True)
            return self._hidden

    def hidden_snapshot(self) -> bool:
        with self._lock:
            return self._hidden

    def set_level(self, level: float) -> None:
        self.update(level=level)

    def set_text(self, role: str, text: str, force: bool = True) -> None:
        self.update(role=role, text=text, force=force)

    def set_task(self, task: str, kind: str = "") -> None:
        """Compatibility helper for callers that only know the old task shape."""
        self.update(task=task, task_kind=kind)
        if not task:
            self.clear_job()

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------

    def set_job(
        self,
        *,
        job_id: str,
        kind: str,
        title: str,
        detail: str = "",
        status: str = "running",
        progress: float | None = None,
        started_at: float | None = None,
    ) -> None:
        now = time.time()
        with self._lock:
            self._job = {
                "id": str(job_id),
                "kind": str(kind or "task"),
                "title": self._clean(title, 180),
                "detail": self._clean(detail, 240),
                "status": str(status or "running"),
                "progress": self._progress(progress),
                "started_at": round(float(started_at if started_at is not None else now), 3),
                "finished_at": None,
            }
            self._task = self._job["title"]
            self._task_kind = self._job["kind"]
            self._updated = now
            self._write(force=True)

    def update_job(self, *, job_id: str | None = None, **fields) -> None:
        """Update fields on the current job, ignoring unknown keys.

        ``job_id`` is an optional guard for background workers: an older worker
        must not overwrite a newer job that replaced it.
        """
        allowed = {"kind", "title", "detail", "status", "progress"}
        with self._lock:
            if not self._job:
                return
            if job_id is not None and self._job.get("id") != job_id:
                return
            changed = False
            for key, value in fields.items():
                if key not in allowed or value is None:
                    continue
                if key in {"title", "detail", "kind", "status"}:
                    value = self._clean(value, 180 if key == "title" else 240)
                elif key == "progress":
                    value = self._progress(value)
                if value != self._job.get(key):
                    self._job[key] = value
                    changed = True
            if changed:
                self._task = self._job["title"]
                self._task_kind = self._job["kind"]
                self._updated = time.time()
                self._write(force=True)

    def finish_job(
        self,
        status: str = "done",
        *,
        job_id: str | None = None,
        title: str | None = None,
        detail: str | None = None,
    ) -> None:
        with self._lock:
            if not self._job:
                return
            if job_id is not None and self._job.get("id") != job_id:
                return
            now = time.time()
            self._job["status"] = str(status or "done")
            self._job["finished_at"] = round(now, 3)
            if title is not None:
                self._job["title"] = self._clean(title, 180)
            if detail is not None:
                self._job["detail"] = self._clean(detail, 240)
            self._task = self._job["title"]
            self._task_kind = self._job["kind"]
            self._updated = now
            self._write(force=True)

    def clear_job(self) -> None:
        with self._lock:
            if self._job is None and not self._task:
                return
            self._job = None
            self._task = ""
            self._task_kind = ""
            self._updated = time.time()
            self._write(force=True)

    def job_snapshot(self) -> dict | None:
        with self._lock:
            return dict(self._job) if self._job else None

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------

    def set_approval(
        self,
        *,
        call_id: str,
        tool: str,
        preview: str,
        risk: str,
    ) -> None:
        """Publish a pending approval for the interactive popup."""
        now = time.time()
        with self._lock:
            self._approval = {
                "id": str(call_id),
                "tool": self._clean(tool, 80),
                "preview": self._clip(preview, 560),
                "risk": self._clean(risk, 32),
            }
            self._updated = now
            self._write(force=True)

    def clear_approval(self, call_id: str | None = None) -> None:
        """Clear the pending approval, optionally only if the id matches."""
        with self._lock:
            if self._approval is None:
                return
            if call_id is not None and self._approval.get("id") != str(call_id):
                return
            self._approval = None
            self._updated = time.time()
            self._write(force=True)

    def approval_snapshot(self) -> dict | None:
        with self._lock:
            return dict(self._approval) if self._approval else None

    @staticmethod
    def _clean(value: object, limit: int) -> str:
        return " ".join(str(value or "").split())[:limit]

    @staticmethod
    def _clip(value: object, limit: int) -> str:
        text = str(value or "").strip()
        if len(text) > limit:
            return text[: max(0, limit - 1)] + "…"
        return text

    @staticmethod
    def _progress(value: object) -> float | None:
        if value is None or value == "":
            return None
        try:
            return round(max(0.0, min(1.0, float(value))), 4)
        except (TypeError, ValueError):
            return None


overlay = Overlay()
