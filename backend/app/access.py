from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import config
from .db import db

HOME = Path.home()
SECRET_DIRS = {".ssh", ".gnupg", ".password-store"}
SECRET_PATHS = {HOME / ".local/share/keyrings"}
BLOCKED_GRANT_PATHS = {
    Path("/boot"),
    Path("/dev"),
    Path("/etc"),
    Path("/proc"),
    Path("/root"),
    Path("/sys"),
    Path("/usr"),
    Path("/var/lib"),
}
IGNORED_SEARCH_DIRS = {
    ".git", "node_modules", ".cache", ".venv", "venv", "__pycache__", ".mypy_cache",
    ".pytest_cache", "dist", "build", ".next", ".npm", ".cargo", ".rustup", "models",
    "Android", ".gradle", ".local/share/Trash",
}
FULL_ACCESS_ALIASES = {
    "computer", "my computer", "entire computer", "whole computer", "full computer",
    "everything", "all files", "all folders", "all my files", "all my folders",
    "entire system", "whole system", "my system", "system",
}
PROJECT_MARKERS = (
    ".git", "package.json", "pyproject.toml", "Cargo.toml", "go.mod",
    "CMakeLists.txt", "pom.xml", "build.gradle", "config.toml",
)

GRANT_RE = re.compile(
    r"(?is)\b(?:i(?:'m|\s+am)?\s+)?"
    r"(?:give|grant|giving|granting)\s+"
    r"(?:(?:you|jarvis|the\s+assistant)\s+)?"
    r"(?:(?P<mode>read(?:[-\s]?only)?|write|full|complete|entire|whole)\s+)?"
    r"(?:access|permission)\s+(?:to|for)\s+"
    r"(?P<target>.+?)(?:,?\s+please)?[.!?]*\s*$"
)
REVOKE_RE = re.compile(
    r"(?is)\b(?:i(?:'m|\s+am)?\s+)?"
    r"(?:revoke|remove|take\s+away)\s+"
    r"(?:your\s+)?(?:access|permission)\s+(?:to|for)\s+"
    r"(?P<target>.+?)(?:,?\s+please)?[.!?]*\s*$"
)


def display_path(path: Path) -> str:
    try:
        rel = path.relative_to(HOME)
    except ValueError:
        return str(path)
    return "~" if str(rel) in {"", "."} else f"~/{rel}"


@dataclass
class AccessGrant:
    id: int
    path: str
    mode: str
    is_dir: bool
    source: str
    created_at: float

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "AccessGrant":
        return cls(
            id=int(row["id"]),
            path=str(row["path"]),
            mode=str(row["mode"]),
            is_dir=bool(row["is_dir"]),
            source=str(row.get("source") or "voice"),
            created_at=float(row["created_at"]),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "path": self.path,
            "display": display_path(Path(self.path)),
            "mode": self.mode,
            "is_dir": self.is_dir,
            "source": self.source,
            "created_at": self.created_at,
        }


@dataclass
class ParsedCommand:
    kind: str
    mode: str
    target: str


def _clean_target(raw: str) -> str:
    text = str(raw or "").strip().strip("'\"`“”‘’")
    looks_literal = text.startswith(("/", "~", ".")) or (
        "/" in text and not re.match(r"(?i)^(?:the|my|our)\s+", text)
    )
    if not looks_literal:
        text = re.sub(r"\bslash\b", "/", text, flags=re.I)
        text = re.sub(r"\btilde\b", "~", text, flags=re.I)
        text = re.sub(r"\s*\bunderscore\b\s*", "_", text, flags=re.I)
        text = re.sub(r"\s*\b(?:dot|period)\b\s*", ".", text, flags=re.I)
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"^(?:the|my|our)\s+", "", text, flags=re.I)
        text = re.sub(r"^(?:folder|directory|file)\s+", "", text, flags=re.I)
        if not text.startswith(("/", "~", ".")):
            text = re.sub(r"\s+(?:folder|directory|file)$", "", text, flags=re.I)
    text = re.sub(r"\s*/\s*", "/", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(" .,!?")


def parse_user_command(text: str) -> ParsedCommand | None:
    match = GRANT_RE.search(text or "")
    if match:
        target = _clean_target(match.group("target"))
        mode = (match.group("mode") or "write").lower()
        return ParsedCommand(
            kind="grant",
            mode="read" if mode.startswith("read") else "write",
            target=target,
        )
    match = REVOKE_RE.search(text or "")
    if match:
        return ParsedCommand(
            kind="revoke",
            mode="write",
            target=_clean_target(match.group("target")),
        )
    return None


class AccessManager:
    """Persistent, user-granted file access plus recent file activity."""

    def __init__(self) -> None:
        self.hub: Any = None
        self._grants: dict[int, AccessGrant] = {}
        self._file_events: list[dict[str, Any]] = []
        self._recent_paths: list[str] = []
        self._active_roots: list[str] = []
        self._undo_stack: list[dict[str, Any]] = []
        self.reload()
        self._load_active_project()

    def bind(self, hub: Any) -> None:
        self.hub = hub
        self.reload()

    def reload(self) -> None:
        try:
            rows = db.list_grants()
        except Exception:
            rows = []
        self._grants = {int(row["id"]): AccessGrant.from_row(row) for row in rows}

    def roots(self) -> list[Path]:
        out: list[Path] = []
        for entry in config.tools.allowed_roots:
            out.append(Path(entry).expanduser().resolve())
        return out

    def grants(self) -> list[AccessGrant]:
        return sorted(self._grants.values(), key=lambda grant: grant.path)

    def snapshot(self) -> list[dict[str, Any]]:
        return [grant.as_dict() for grant in self.grants()]

    def recent_file_events(self) -> list[dict[str, Any]]:
        return list(self._file_events)

    @staticmethod
    def _within(path: Path, base: Path, base_is_dir: bool) -> bool:
        return path == base or (base_is_dir and base in path.parents)

    def _load_active_project(self) -> None:
        try:
            value = db.get_setting("active_project")
        except Exception:
            value = None
        if value:
            p = Path(value).expanduser()
            if p.exists() and p.is_dir():
                resolved = str(p.resolve())
                self._active_roots = [resolved] + [r for r in self._active_roots if r != resolved]

    def active_project(self) -> str | None:
        for root in self._active_roots:
            p = Path(root)
            if p.exists() and p.is_dir():
                return str(p)
        return None

    def _looks_like_project(self, path: Path) -> bool:
        try:
            p = path.resolve()
        except OSError:
            p = path
        if not p.is_dir() or p == HOME:
            return False
        for base in (Path("/mnt"), Path("/media"), Path("/opt"), Path("/srv"), Path("/run/media")):
            if p == base:
                return False
        return any((p / marker).exists() for marker in PROJECT_MARKERS)

    async def set_active_project(self, raw: str) -> Path:
        path = self.resolve_user_path(raw, kind="dir")
        if not path.exists() or not path.is_dir():
            raise FileNotFoundError(f"{path} is not a directory")
        if not self.is_allowed(path, write=False):
            raise PermissionError(f"{display_path(path)} is outside the allowed folders.")
        resolved = str(path.resolve())
        self._active_roots = [resolved] + [r for r in self._active_roots if r != resolved][:4]
        db.set_setting("active_project", resolved)
        if self.hub:
            await self.hub.broadcast({"type": "project", "active_project": resolved, "message": f"Active project: {display_path(path)}"})
        return path

    async def clear_active_project(self) -> None:
        self._active_roots = []
        try:
            db.set_setting("active_project", "")
        except Exception:
            pass
        if self.hub:
            await self.hub.broadcast({"type": "project", "active_project": None, "message": "Active project cleared."})

    def note_path(self, path: Path) -> None:
        try:
            resolved = str(path.resolve())
        except OSError:
            resolved = str(path)
        self._recent_paths = [p for p in self._recent_paths if p != resolved][:19]
        self._recent_paths.insert(0, resolved)
        parent = str(Path(resolved).parent)
        if parent not in self._active_roots:
            # prefer likely project roots
            cur = Path(resolved)
            chosen = None
            for candidate in [cur if cur.is_dir() else cur.parent, *cur.parents]:
                if self._looks_like_project(candidate):
                    chosen = str(candidate)
                    break
            root = chosen or parent
            # Don't override explicit active project; only fill if empty.
            if not self._active_roots:
                self._active_roots = [root]
            elif root in self._active_roots:
                pass
            else:
                self._active_roots = self._active_roots[:1] + [r for r in self._active_roots[1:] if r != root] + [root]

    def _search_roots(self) -> list[Path]:
        roots: list[Path] = []
        seen: set[Path] = set()
        for raw in [*self._active_roots, *[str(p) for p in self.roots()], *[g.path for g in self.grants()]]:
            try:
                resolved = Path(raw).expanduser().resolve()
            except OSError:
                continue
            if resolved in seen or not resolved.exists():
                continue
            seen.add(resolved)
            roots.append(resolved)
        if not roots:
            roots.append(HOME)
        return roots

    @staticmethod
    def _looks_like_path(text: str) -> bool:
        return (
            text.startswith(("/", "~"))
            or "/" in text
            or "\\" in text
            or text in {".", ".."}
            or text.startswith(("./", "../"))
        )

    @staticmethod
    def _looks_like_file_name(text: str) -> bool:
        return re.search(r"\.[A-Za-z0-9]{1,12}$", text.strip()) is not None

    def _score_match(self, query: str, path: Path) -> tuple[int, int, int, int, int, int, str]:
        q = query.lower().strip().rstrip("/")
        name = path.name.lower()
        full = str(path).lower()
        rel = display_path(path).lower()
        exact = 0 if name == q or rel == q.lower() or full == q else 1
        starts = 0 if name.startswith(q) else 1
        contains = 0 if q in name else (1 if q in full else 2)
        # Prefer active/recent project roots.
        active = 1
        for i, root in enumerate(self._active_roots):
            try:
                rp = Path(root).resolve()
                if path == rp or rp in path.parents:
                    active = 0 if i == 0 else 1
                    break
            except OSError:
                continue
        # Penalize hidden/system-ish paths.
        hidden = 1 if any(part.startswith('.') and part not in {'.', '..'} for part in path.parts[len(HOME.parts):]) else 0
        depth = len(path.parts)
        return (exact, active, starts, contains, hidden, depth, full)

    def _preferred_search_roots(self) -> list[Path]:
        roots: list[Path] = []
        seen: set[Path] = set()
        candidates = [
            Path.cwd(),
            HOME / "jarvis",
            HOME / "projects",
            HOME / "code",
            HOME / "src",
            HOME / "Documents",
            HOME / "Desktop",
            HOME / "Downloads",
            *self._search_roots(),
        ]
        for root in candidates:
            try:
                resolved = root.resolve()
            except OSError:
                continue
            if resolved in seen or not resolved.exists() or not resolved.is_dir():
                continue
            if not self.is_allowed(resolved, write=False):
                # Keep allowed roots only; grants/home should pass.
                continue
            seen.add(resolved)
            roots.append(resolved)
        return roots

    def _run_name_search(self, root: Path, query: str, kind: str | None, limit: int) -> list[Path]:
        q = query.strip()
        if not q:
            return []
        results: list[Path] = []
        # Fast path: ripgrep --files with glob.
        rg = shutil.which("rg")
        if rg:
            glob = f"*{q}*"
            cmd = [rg, "--files", "--hidden", "--max-depth", "6", "-g", glob]
            for ignored in ["!.git", "!node_modules", "!.cache", "!.venv", "!venv", "!__pycache__", "!models", "!Android", "!.local/share/Steam", "!.steam", "!.wine"]:
                cmd.extend(["-g", ignored])
            try:
                proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=8)
                lines = proc.stdout.splitlines()
            except Exception:
                lines = []
            for line in lines:
                candidate = (root / line).resolve()
                if not candidate.exists():
                    continue
                if kind == "dir" and not candidate.is_dir():
                    continue
                if kind == "file" and not candidate.is_file():
                    continue
                results.append(candidate)
                if len(results) >= limit:
                    return results
            # Also find matching directories by name when rg --files won't show them.
            if kind != "file":
                try:
                    proc = subprocess.run(
                        ["find", str(root), "-maxdepth", "6", "-type", "d", "-iname", f"*{q}*"],
                        capture_output=True, text=True, timeout=8,
                    )
                    for line in proc.stdout.splitlines():
                        candidate = Path(line).resolve()
                        if not candidate.exists() or not candidate.is_dir():
                            continue
                        results.append(candidate)
                        if len(results) >= limit:
                            return results
                except Exception:
                    pass
            return results

        # Fallback: bounded os.walk.
        base_depth = len(root.parts)
        scanned = 0
        for current, dirs, files in os.walk(root):
            current_path = Path(current)
            depth = len(current_path.parts) - base_depth
            dirs[:] = [d for d in dirs if d not in IGNORED_SEARCH_DIRS and not d.startswith(".")]
            if depth > 5:
                dirs[:] = []
                continue
            names = files if kind == "file" else (dirs if kind == "dir" else dirs + files)
            for name in names:
                scanned += 1
                if scanned > 5000:
                    return results
                if q.lower() in name.lower():
                    candidate = (current_path / name).resolve()
                    if kind == "dir" and not candidate.is_dir():
                        continue
                    if kind == "file" and not candidate.is_file():
                        continue
                    results.append(candidate)
                    if len(results) >= limit:
                        return results
        return results

    def locate(self, raw: str | Path, kind: str | None = None, limit: int = 8) -> list[Path]:
        text = str(raw or "").strip().strip("'\"`")
        if not text:
            return []
        path = Path(text).expanduser()
        candidates: list[Path] = []
        if path.is_absolute():
            candidates.append(path)
        else:
            candidates.append((Path.cwd() / path))
            candidates.append(HOME / path)
            for root in self._preferred_search_roots():
                candidates.append(root / path)
        seen: set[Path] = set()
        out: list[Path] = []
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved in seen or not resolved.exists():
                continue
            if kind == "dir" and not resolved.is_dir():
                continue
            if kind == "file" and not resolved.is_file():
                continue
            seen.add(resolved)
            out.append(resolved)
            if len(out) >= limit:
                return out

        explicit = self._looks_like_path(text) or path.is_absolute()
        if explicit:
            return out

        query = text.rstrip("/").split("/")[-1] if ("/" in text or "\\" in text) else text
        query = query.strip()
        if len(query) < 2:
            return out

        matches: list[Path] = []
        for root in self._preferred_search_roots():
            for match in self._run_name_search(root, query, kind, limit=limit * 3):
                if match in seen or match in matches:
                    continue
                matches.append(match)
            # stop early when we have a clear exact match
            exact = [m for m in matches if m.name.lower() == query.lower()]
            if exact:
                matches = exact + [m for m in matches if m not in exact]
                break
        matches = sorted(set(matches), key=lambda p: self._score_match(query, p))
        for match in matches:
            if match in seen:
                continue
            seen.add(match)
            out.append(match)
            if len(out) >= limit:
                break
        return out

    def resolve_user_path(self, raw: str | Path, write: bool = False, kind: str | None = None) -> Path:
        text = str(raw or "").strip().strip("'\"`")
        if not text:
            raise ValueError("path is required")
        path = Path(text).expanduser()
        absolute = path.is_absolute()

        def usable(candidate: Path) -> Path | None:
            try:
                resolved = candidate.expanduser().resolve()
            except OSError:
                resolved = candidate
            if not resolved.exists():
                return None
            if kind == "dir" and not resolved.is_dir():
                return None
            if kind == "file" and not resolved.is_file():
                return None
            return resolved

        bare = "/" not in text and "\\" not in text
        explicit = (
            absolute
            or text.startswith("~")
            or text in {".", ".."}
            or text.startswith(("./", "../"))
        )
        direct = path if absolute else (HOME / path)
        if explicit:
            # Explicit paths resolve exactly where written; for relative
            # navigation (./, ../) HOME is still the starting point.
            hit = usable(direct)
            if hit is not None:
                return hit
            try:
                return direct.resolve()
            except OSError:
                return direct

        active = self.active_project()

        # Relative names (including ones with a slash) are tried against the
        # active project, cwd, grants and roots before falling back.
        candidates: list[Path] = []
        if active:
            candidates.append(Path(active) / path)
        candidates.append(Path.cwd() / path)
        candidates.append(HOME / path)
        for grant in self.grants():
            candidates.append(Path(grant.path) / path)
        for root in self.roots():
            candidates.append(root / path)
        for candidate in candidates:
            hit = usable(candidate)
            if hit is not None:
                return hit

        if not bare:
            # A new file inside the active project / cwd.
            if write:
                base = Path(active) if active else Path.cwd()
                try:
                    return (base / path).resolve()
                except OSError:
                    return base / path
            try:
                return direct.resolve()
            except OSError:
                return direct

        matches = self.locate(text, kind=kind, limit=8)
        # Prefer matches already allowed for the requested operation.
        allowed = [m for m in matches if self.is_allowed(m, write=write)]
        pool = allowed or matches
        if not pool:
            if write:
                base = Path(active) if active else HOME
                try:
                    return (base / path).resolve()
                except OSError:
                    return base / path
            try:
                return direct.resolve()
            except OSError:
                return direct
        if len(pool) == 1:
            return pool[0]
        query_name = text.rstrip('/').split('/')[-1].lower()
        exact = [m for m in pool if m.name.lower() == query_name]
        scoped = exact or pool
        cwd = Path.cwd().resolve()
        in_cwd = [m for m in scoped if cwd == m or cwd in m.parents]
        if len(in_cwd) == 1:
            return in_cwd[0]
        # Prefer strongest score if clearly best.
        ranked = sorted(scoped, key=lambda p: self._score_match(query_name, p))
        if ranked:
            best = self._score_match(query_name, ranked[0])
            second = self._score_match(query_name, ranked[1]) if len(ranked) > 1 else None
            if second is None or best[:5] < second[:5]:
                return ranked[0]
            # Inside the active project, prefer the shallower match when
            # otherwise equally good (e.g. config.toml vs src/config.toml).
            active = self.active_project()
            if second is not None and active:
                try:
                    ap = Path(active).resolve()
                except OSError:
                    ap = Path(active)
                first_in = ranked[0] == ap or ap in ranked[0].parents
                second_in = ranked[1] == ap or ap in ranked[1].parents
                if first_in and second_in and best[5] < second[5]:
                    return ranked[0]
        if len(exact) == 1:
            return exact[0]
        options = "\n".join(f"- {display_path(m)}" for m in ranked[:6])
        raise FileNotFoundError(
            f"I found multiple matches for '{text}'. Be more specific or use one of these paths:\n{options}"
        )

    def resolve_grant_target(self, raw: str, spoken: bool = False) -> Path:
        text = _clean_target(raw) if spoken else str(raw or "").strip().strip("'\"`")
        if not text:
            raise ValueError("path is required")
        if text.lower() in FULL_ACCESS_ALIASES:
            raise ValueError("__FULL_ACCESS__")
        path = Path(text).expanduser()
        candidates: list[Path] = []
        if path.is_absolute():
            candidates.append(path)
        else:
            candidates.extend([HOME / path, Path("/") / path])
            if " " in text and "/" not in text:
                candidates.append(Path("/") / text.replace(" ", "/"))
            if "/" not in text:
                for base in (
                    HOME / "Documents",
                    HOME / "Downloads",
                    HOME / "Desktop",
                    HOME / "Projects",
                    HOME / "projects",
                    HOME / "code",
                    HOME / "src",
                ):
                    candidates.append(base / path)
        seen: set[Path] = set()
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            if resolved.exists():
                return resolved
        # Fuzzy/name lookup for mentioned folders/files.
        matches = self.locate(text, kind=None, limit=8)
        if len(matches) == 1:
            return matches[0]
        exact = [m for m in matches if m.name.lower() == text.lower()]
        if len(exact) == 1:
            return exact[0]
        if matches:
            options = "\n".join(f"- {display_path(m)}" for m in matches[:6])
            raise FileNotFoundError(
                f"I found multiple matches for '{text}'. Say the exact path:\n{options}"
            )
        raise FileNotFoundError(f"I couldn't find '{text}'")

    @staticmethod
    def _is_secret(path: Path) -> bool:
        if any(part in SECRET_DIRS for part in path.parts):
            return True
        return any(path == secret or secret in path.parents for secret in SECRET_PATHS)

    @classmethod
    def _validate_grant(cls, path: Path) -> None:
        if path == Path("/"):
            raise PermissionError("Refusing to grant access to the filesystem root.")
        for blocked in BLOCKED_GRANT_PATHS:
            if path == blocked or blocked in path.parents:
                raise PermissionError(f"Refusing to grant access to protected system path {blocked}.")
        if cls._is_secret(path):
            raise PermissionError("Refusing to grant access to secrets folders.")
        if not path.exists():
            raise FileNotFoundError(f"{path} does not exist.")

    def is_allowed(self, path: Path, write: bool = False) -> bool:
        if any(self._within(path, root, True) for root in self.roots()):
            return True
        for grant in self._grants.values():
            if self._within(path, Path(grant.path), grant.is_dir):
                if not write or grant.mode == "write":
                    return True
        return False

    def safe_path(self, raw: str | Path, write: bool = False, kind: str | None = None) -> Path:
        path = self.resolve_user_path(raw, write=write, kind=kind)
        if self._is_secret(path):
            raise PermissionError("Refusing to access secrets folders.")
        if not self.is_allowed(path, write=write):
            need = "write" if write else "read"
            raise PermissionError(
                f"{path} is outside the allowed folders. Say 'I give you access to {path}' to grant {need} access."
            )
        return path

    def is_secret(self, path: Path) -> bool:
        return self._is_secret(path)

    def has_write_grant(self, path: Path) -> bool:
        for grant in self._grants.values():
            if grant.mode != "write":
                continue
            if self._within(path, Path(grant.path), grant.is_dir):
                return True
        return False

    async def _broadcast_state(self) -> None:
        if self.hub:
            await self.hub.broadcast({"type": "access", "grants": self.snapshot()})

    def full_access_targets(self) -> list[Path]:
        targets = [HOME]
        for candidate in [Path("/mnt"), Path("/media"), Path("/opt"), Path("/srv"), Path("/run/media")]:
            if candidate.exists():
                targets.append(candidate)
        user_media = Path("/run/media") / os.environ.get("USER", "")
        if user_media.exists():
            targets.append(user_media)
        # Keep unique existing paths that are not blocked.
        out: list[Path] = []
        seen: set[Path] = set()
        for target in targets:
            try:
                resolved = target.resolve()
            except OSError:
                continue
            if resolved in seen or not resolved.exists():
                continue
            seen.add(resolved)
            try:
                self._validate_grant(resolved)
            except Exception:
                continue
            out.append(resolved)
        return out

    async def grant_many(self, raws: list[str], mode: str = "write", source: str = "voice") -> list[AccessGrant]:
        grants: list[AccessGrant] = []
        for raw in raws:
            grants.append(await self.grant(raw, mode=mode, source=source))
        return grants

    async def grant(self, raw: str, mode: str = "write", source: str = "voice") -> AccessGrant:
        text = _clean_target(raw) if source in {"voice", "command"} else str(raw or "").strip().strip("'\"")
        if text.lower() in FULL_ACCESS_ALIASES:
            raise ValueError("Use the full-access command to grant computer access.")
        path = self.resolve_grant_target(raw, spoken=source in {"voice", "command"})
        self._validate_grant(path)
        normalized = "read" if str(mode).lower().startswith("read") else "write"
        row = db.add_grant(str(path), normalized, path.is_dir(), source)
        grant = AccessGrant.from_row(row)
        self._grants[grant.id] = grant
        db.log_action(
            "access_grant",
            {"path": str(path), "mode": normalized, "source": source},
            True,
            f"{normalized} access granted to {path}",
            approved=True,
        )
        await self._broadcast_state()
        if self.hub:
            await self.hub.broadcast(
                {
                    "type": "access_granted",
                    "grant": grant.as_dict(),
                    "message": f"Access granted to {grant.as_dict()['display']} ({normalized}).",
                }
            )
        # If the granted folder clearly looks like a project and no project is
        # active yet, make it the working context automatically.
        if not self.active_project() and self._looks_like_project(path):
            try:
                await self.set_active_project(str(path))
            except Exception:
                pass
        return grant

    async def revoke(self, grant_id: int | None = None, path: str | None = None) -> list[AccessGrant]:
        removed: list[AccessGrant] = []
        if grant_id is not None:
            row = db.remove_grant(grant_id=grant_id)
            if row:
                grant = AccessGrant.from_row(row)
                self._grants.pop(grant.id, None)
                removed.append(grant)
        elif path:
            target = self.resolve_user_path(path)
            for grant in list(self._grants.values()):
                grant_path = Path(grant.path)
                if grant_path == target or target in grant_path.parents:
                    row = db.remove_grant(grant_id=grant.id)
                    if row:
                        self._grants.pop(grant.id, None)
                        removed.append(grant)
        if removed:
            for grant in removed:
                db.log_action(
                    "access_revoke",
                    {"path": grant.path, "mode": grant.mode},
                    True,
                    f"access revoked for {grant.path}",
                    approved=True,
                )
            # Drop the active project if it lived inside a revoked grant.
            active = self.active_project()
            if active:
                active_path = Path(active)
                for grant in removed:
                    revoked = Path(grant.path)
                    if revoked == active_path or revoked in active_path.parents:
                        await self.clear_active_project()
                        break
            await self._broadcast_state()
            if self.hub:
                await self.hub.broadcast(
                    {
                        "type": "access_revoked",
                        "ids": [grant.id for grant in removed],
                        "paths": [grant.path for grant in removed],
                        "message": "Access revoked for "
                        + ", ".join(grant.as_dict()["display"] for grant in removed)
                        + ".",
                    }
                )
        return removed

    async def handle_user_command(self, text: str) -> tuple[str | None, str]:
        raw = (text or "").strip()
        lower = re.sub(r"\s+", " ", raw.lower().strip(" .!?"))

        project_target: str | None = None
        project_patterns = (
            r"(?:please\s+)?(?:use|set|switch|change|make)\s+(?:the\s+)?(?:active\s+)?project\s+(?:to\s+|as\s+)?(.+)",
            r"(?:please\s+)?(?:use|set|switch|change)\s+(.+?)\s+as\s+(?:the\s+)?active\s+project",
            r"(?:the\s+)?active\s+project\s+(?:is|=|should\s+be)\s+(.+)",
            r"(?:open|work\s+on|work\s+with|switch\s+to)\s+(?:the\s+)?project\s+(.+)",
            r"(?:work\s+on|work\s+with|open)\s+(?:the\s+)?(.+?)\s+project",
        )
        for pattern in project_patterns:
            m = re.match(pattern, raw, re.I)
            if m:
                project_target = _clean_target(m.group(1))
                break
        if project_target:
            try:
                project = await self.set_active_project(project_target)
                return f"Active project set to {display_path(project)}.", ""
            except Exception as exc:
                return f"I couldn't set the active project: {exc}", ""

        clear_project_phrases = {
            "clear project", "clear active project", "clear the active project",
            "unset project", "unset active project", "unset the active project",
            "remove active project", "remove the active project",
            "forget project", "forget the active project", "no active project",
            "stop using project", "stop using the active project", "reset project",
        }
        if lower in clear_project_phrases:
            await self.clear_active_project()
            return "Active project cleared.", ""

        active_project_phrases = {
            "what is the active project", "what's the active project",
            "which project is active", "current project", "what project am i working on",
            "which project am i working on", "what is my active project",
            "what's my active project", "where am i working",
        }
        if lower in active_project_phrases:
            active = self.active_project()
            if active:
                return f"Current active project: {display_path(Path(active))}.", ""
            return "No active project is set.", ""

        parsed = parse_user_command(text)
        if parsed is None:
            return None, text

        if parsed.kind == "grant":
            target = parsed.target
            if not target:
                return "Tell me the folder or file path to grant access to.", ""
            normalized_target = target.strip().lower()
            if normalized_target in FULL_ACCESS_ALIASES or normalized_target.replace("my ", "", 1) in FULL_ACCESS_ALIASES:
                targets = self.full_access_targets()
                granted = []
                for path in targets:
                    try:
                        granted.append(await self.grant(str(path), parsed.mode, source="voice"))
                    except Exception:
                        continue
                if granted:
                    names = ", ".join(g.as_dict()["display"] for g in granted[:6])
                    more = "" if len(granted) <= 6 else f" and {len(granted) - 6} more"
                    return (
                        f"Access granted for {names}{more} ({parsed.mode}). System paths and secrets folders remain protected.",
                        "",
                    )
                return "I couldn't grant computer access because no safe locations were available.", ""
            try:
                grant = await self.grant(target, parsed.mode, source="voice")
                return f"Access granted to {grant.as_dict()['display']} ({grant.mode}).", ""
            except FileNotFoundError:
                pass
            except Exception as exc:
                return f"I couldn't grant access: {exc}", ""

            for separator in (" and then ", " then ", " and ", "; ", ", "):
                if separator not in target:
                    continue
                left, right = target.split(separator, 1)
                try:
                    grant = await self.grant(left, parsed.mode, source="voice")
                    return (
                        f"Access granted to {grant.as_dict()['display']} ({grant.mode}).",
                        right.strip(),
                    )
                except FileNotFoundError:
                    continue
                except Exception as exc:
                    return f"I couldn't grant access: {exc}", ""
            # Last resort: name lookup suggestions.
            try:
                matches = self.locate(target, limit=6)
            except Exception:
                matches = []
            if matches:
                options = ", ".join(display_path(m) for m in matches[:5])
                return (
                    f"I couldn't find '{target}' exactly. I did find: {options}. Say the exact path to grant.",
                    "",
                )
            short = target[:160] + ("…" if len(target) > 160 else "")
            return (
                f"I couldn't find '{short}'. Say the exact path, for example: "
                "I give you access to /home/user/projects/myapp.",
                "",
            )

        if not parsed.target:
            return "Tell me the folder or file path to revoke access to.", ""
        try:
            removed = await self.revoke(path=parsed.target)
        except Exception as exc:
            return f"I couldn't revoke access: {exc}", ""
        if removed:
            names = ", ".join(grant.as_dict()["display"] for grant in removed)
            return f"Access revoked for {names}.", ""
        return f"I don't have a separate grant for {parsed.target}.", ""

    def record_undo(self, path: Path, before_exists: bool, before_content: str = "") -> None:
        self._undo_stack.append({
            "path": str(path),
            "before_exists": before_exists,
            "before_content": before_content if len(before_content) <= 200_000 else "",
            "truncated": len(before_content) > 200_000,
            "at": time.time(),
        })
        del self._undo_stack[:-20]

    def pop_undo(self) -> dict[str, Any] | None:
        if not self._undo_stack:
            return None
        return self._undo_stack.pop()

    async def undo_last(self) -> str:
        entry = self.pop_undo()
        if not entry:
            return "No file change to undo."
        path = Path(entry["path"])
        if not self.is_allowed(path, write=True):
            self._undo_stack.append(entry)
            return f"Can't undo {display_path(path)} because write access is not granted."
        if entry.get("truncated"):
            return f"Can't undo {display_path(path)} because the original content was too large."
        if entry["before_exists"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(entry["before_content"])
            await self.file_event("undo", path, "restored previous content")
            return f"Restored previous content for {display_path(path)}."
        if path.exists():
            path.unlink()
            await self.file_event("undo", path, "deleted newly created file")
            return f"Removed {display_path(path)} (it did not exist before)."
        return f"Nothing to undo for {display_path(path)}."

    async def file_event(
        self,
        action: str,
        path: str | Path,
        summary: str = "",
        diff: str | None = None,
        ok: bool = True,
    ) -> None:
        file_path = Path(path)
        if ok:
            try:
                self.note_path(file_path)
            except Exception:
                pass
        event = {
            "id": uuid.uuid4().hex[:10],
            "action": action,
            "path": str(file_path),
            "display": display_path(file_path),
            "summary": summary,
            "diff": diff,
            "ok": ok,
            "at": time.time(),
        }
        self._file_events.insert(0, event)
        del self._file_events[20:]
        if self.hub:
            await self.hub.broadcast({"type": "file_event", "event": event})

    def prompt_summary(self) -> str:
        lines = [
            f"Current user: {HOME.name}. Home directory: {HOME}. "
            "Always use this exact username and path; never invent /home/user or another placeholder."
        ]
        active = self.active_project()
        if active:
            lines.append(f"Active project: {display_path(Path(active))} ({active}). Prefer this folder when resolving ambiguous file names.")
        grants = self.grants()
        if not grants:
            lines.append(
                "No extra file-access grants are active. Home is readable, but writes outside "
                "an explicit grant still need approval."
            )
        else:
            lines.append("File access granted by the user:")
            for grant in grants:
                lines.append(f"- {grant.mode}: {grant.as_dict()['display']}")
            lines.append(
                "Home remains readable; writes outside these grants still need approval. "
                "Shell commands always need approval."
            )
        return "\n".join(lines)


access = AccessManager()
