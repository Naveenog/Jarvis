from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import DATA_DIR


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (DATA_DIR / "jarvis.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    tool_calls TEXT,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    tool TEXT NOT NULL,
                    args TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    result TEXT NOT NULL,
                    approved INTEGER
                );
                CREATE TABLE IF NOT EXISTS access_grants (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL UNIQUE,
                    mode TEXT NOT NULL DEFAULT 'write',
                    is_dir INTEGER NOT NULL DEFAULT 1,
                    source TEXT NOT NULL DEFAULT 'voice',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS playlists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    tracks TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    # ---- messages -------------------------------------------------------
    def add_message(self, role: str, content: str, tool_calls: Any = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO messages(role, content, tool_calls, created_at) VALUES(?,?,?,?)",
                (role, content, json.dumps(tool_calls) if tool_calls else None, time.time()),
            )

    def recent_messages(self, limit: int = 24) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content, tool_calls FROM messages ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for row in reversed(rows):
            msg = {"role": row["role"], "content": row["content"]}
            if row["tool_calls"]:
                msg["tool_calls"] = json.loads(row["tool_calls"])
            out.append(msg)
        return out

    def clear_messages(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM messages")

    # ---- facts ----------------------------------------------------------
    def add_fact(self, text: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO facts(text, created_at) VALUES(?,?)", (text, time.time())
            )

    def search_facts(self, query: str, limit: int = 10) -> list[str]:
        words = [w.lower() for w in query.split() if len(w) > 2]
        with self._lock:
            rows = self._conn.execute(
                "SELECT text FROM facts ORDER BY id DESC LIMIT 200"
            ).fetchall()
        scored: list[tuple[int, str]] = []
        for row in rows:
            text = row["text"]
            score = sum(1 for w in words if w in text.lower())
            if score or not words:
                scored.append((score, text))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [text for _, text in scored[:limit]]

    # ---- playlists ------------------------------------------------------
    @staticmethod
    def _playlist_from_row(row: sqlite3.Row) -> dict:
        try:
            tracks = json.loads(row["tracks"] or "[]")
        except (TypeError, json.JSONDecodeError):
            tracks = []
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "tracks": [str(track) for track in tracks if str(track).strip()],
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def create_playlist(self, name: str, tracks: list[str] | None = None) -> dict:
        clean = " ".join(str(name or "").split())[:120]
        if not clean:
            raise ValueError("playlist name is required")
        clean_tracks = [str(track).strip() for track in (tracks or []) if str(track).strip()]
        now = time.time()
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT id FROM playlists WHERE name = ?", (clean,)
            ).fetchone()
            if row:
                playlist_id = int(row["id"])
                self._conn.execute(
                    "UPDATE playlists SET name=?, tracks=?, updated_at=? WHERE id=?",
                    (clean, json.dumps(clean_tracks), now, playlist_id),
                )
            else:
                cur = self._conn.execute(
                    "INSERT INTO playlists(name, tracks, created_at, updated_at) VALUES(?,?,?,?)",
                    (clean, json.dumps(clean_tracks), now, now),
                )
                playlist_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT * FROM playlists WHERE id = ?", (playlist_id,)
            ).fetchone()
        return self._playlist_from_row(row)

    def get_playlist(self, name: str) -> dict | None:
        clean = " ".join(str(name or "").split())[:120]
        if not clean:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM playlists WHERE name = ? COLLATE NOCASE", (clean,)
            ).fetchone()
            if row is None:
                row = self._conn.execute(
                    "SELECT * FROM playlists WHERE name LIKE ? COLLATE NOCASE ORDER BY id LIMIT 1",
                    (f"%{clean}%",),
                ).fetchone()
        return self._playlist_from_row(row) if row else None

    def add_playlist_tracks(self, name: str, tracks: list[str]) -> dict:
        playlist = self.get_playlist(name)
        if playlist is None:
            return self.create_playlist(name, tracks)
        merged = playlist["tracks"] + [
            str(track).strip() for track in tracks if str(track).strip()
        ]
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE playlists SET tracks=?, updated_at=? WHERE id=?",
                (json.dumps(merged), now, playlist["id"]),
            )
        playlist["tracks"] = merged
        playlist["updated_at"] = now
        return playlist

    def list_playlists(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM playlists ORDER BY name COLLATE NOCASE"
            ).fetchall()
        return [self._playlist_from_row(row) for row in rows]

    def delete_playlist(self, name: str) -> dict | None:
        playlist = self.get_playlist(name)
        if playlist is None:
            return None
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM playlists WHERE id = ?", (playlist["id"],))
        return playlist

    # ---- access grants --------------------------------------------------
    def add_grant(self, path: str, mode: str, is_dir: bool, source: str = "voice") -> dict:
        now = time.time()
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT id FROM access_grants WHERE path = ?", (path,)
            ).fetchone()
            if row:
                grant_id = int(row["id"])
                self._conn.execute(
                    "UPDATE access_grants SET mode=?, is_dir=?, source=?, created_at=? WHERE id=?",
                    (mode, int(is_dir), source, now, grant_id),
                )
            else:
                cur = self._conn.execute(
                    "INSERT INTO access_grants(path, mode, is_dir, source, created_at) VALUES(?,?,?,?,?)",
                    (path, mode, int(is_dir), source, now),
                )
                grant_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT * FROM access_grants WHERE id = ?", (grant_id,)
            ).fetchone()
        return dict(row) if row else {}

    def list_grants(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM access_grants ORDER BY path"
            ).fetchall()
        return [dict(row) for row in rows]

    def remove_grant(self, grant_id: int | None = None, path: str | None = None) -> dict | None:
        with self._lock, self._conn:
            if grant_id is not None:
                row = self._conn.execute(
                    "SELECT * FROM access_grants WHERE id = ?", (grant_id,)
                ).fetchone()
            elif path is not None:
                row = self._conn.execute(
                    "SELECT * FROM access_grants WHERE path = ?", (path,)
                ).fetchone()
            else:
                return None
            if row is None:
                return None
            self._conn.execute("DELETE FROM access_grants WHERE id = ?", (row["id"],))
        return dict(row)

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_setting(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    # ---- audit ----------------------------------------------------------
    def log_action(
        self, tool: str, args: Any, ok: bool, result: str, approved: bool | None = None
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO actions(ts, tool, args, ok, result, approved) VALUES(?,?,?,?,?,?)",
                (
                    time.time(),
                    tool,
                    json.dumps(args, default=str),
                    int(ok),
                    result[:4000],
                    None if approved is None else int(approved),
                ),
            )


db = Database()
