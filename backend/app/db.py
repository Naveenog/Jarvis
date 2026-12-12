from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .config import DATA_DIR


_TRACK_BULLET = re.compile(r"^\s*(?:\d{1,3}[.)]|[-*\u2022])\s*(.+?)\s*$")
_TRACK_HEADER_WORD = re.compile(
    r"\b(?:melod(?:y|ies)|songs?|tracks?|playlists?|collection|mix)\b", re.I
)


def _looks_like_track_header(line: str) -> bool:
    text = line.strip()
    if not text:
        return True
    if text.endswith(":"):
        return True
    words = re.findall(r"[^\W_]+", text)
    return len(words) <= 4 and bool(_TRACK_HEADER_WORD.search(text))


def expand_track_entries(value: Any) -> list[str]:
    """Split a pasted numbered list into individual track queries.

    Local models and clipboard imports sometimes put a whole numbered song list
    into one ``tracks`` item. Playing that as a single yt-dlp search always
    fails, so expand numbered/bulleted lists here.
    """
    text = str(value or "").strip()
    if not text:
        return []
    if "\n" not in text and "\r" not in text:
        return [text.strip().strip("\"'").strip()]

    lines = [
        line.strip()
        for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if line.strip()
    ]
    numbered = [
        match.group(1).strip()
        for line in lines
        if (match := _TRACK_BULLET.match(line))
    ]
    if len(numbered) >= 2:
        entries = numbered
    else:
        entries = [line for line in lines if not _looks_like_track_header(line)]
        if len(entries) < 2:
            entries = lines

    cleaned: list[str] = []
    for entry in entries:
        clean = entry.strip().strip("\"'").strip()
        if clean:
            cleaned.append(clean)
    return cleaned or [text]


class Database:
    _PLAYLIST_FILLER = {
        "playlist",
        "playlists",
        "list",
        "songs",
        "song",
        "music",
        "mix",
        "collection",
        "my",
        "our",
        "the",
        "a",
        "an",
        "of",
        "for",
    }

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
            rows = self._conn.execute("SELECT id, tracks FROM playlists").fetchall()
            for row in rows:
                try:
                    raw = json.loads(row["tracks"] or "[]")
                except (TypeError, json.JSONDecodeError):
                    continue
                current = [str(track) for track in raw if str(track).strip()]
                clean = self._clean_track_list(current)
                if clean != current:
                    self._conn.execute(
                        "UPDATE playlists SET tracks=? WHERE id=?",
                        (json.dumps(clean), row["id"]),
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
    def _clean_track_list(tracks: Any) -> list[str]:
        out: list[str] = []
        for track in tracks or []:
            out.extend(expand_track_entries(track))
        return out

    @classmethod
    def _playlist_from_row(cls, row: sqlite3.Row) -> dict:
        try:
            tracks = json.loads(row["tracks"] or "[]")
        except (TypeError, json.JSONDecodeError):
            tracks = []
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "tracks": cls._clean_track_list(tracks),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    @staticmethod
    def _playlist_words(value: str) -> list[str]:
        text = unicodedata.normalize("NFKC", str(value or "")).casefold()
        return re.findall(r"[^\W_]+", text, re.UNICODE)

    @classmethod
    def _playlist_key(cls, value: str) -> str:
        words = cls._playlist_words(value)
        meaningful = [word for word in words if word not in cls._PLAYLIST_FILLER]
        return "".join(meaningful or words)

    @classmethod
    def playlist_match_score(cls, query: str, stored: str) -> float:
        """Score a loose playlist name match from 0 to 1.

        Collapsing whitespace, punctuation, and generic words makes
        "Hiphop tamil" match "Hip Hop Tamil Playlist" without matching an
        unrelated playlist that merely shares a short word.
        """
        q_words = cls._playlist_words(query)
        s_words = cls._playlist_words(stored)
        q_meaning = [word for word in q_words if word not in cls._PLAYLIST_FILLER]
        s_meaning = [word for word in s_words if word not in cls._PLAYLIST_FILLER]
        q_meaning = q_meaning or q_words
        s_meaning = s_meaning or s_words
        q_key = "".join(q_meaning)
        s_key = "".join(s_meaning)
        if not q_key or not s_key:
            return 0.0
        if q_key == s_key:
            return 1.0
        if "".join(sorted(q_meaning)) == "".join(sorted(s_meaning)):
            return 0.99

        q_set, s_set = set(q_meaning), set(s_meaning)
        if q_set and q_set <= s_set:
            return 0.85 + 0.12 * (len(q_set) / len(s_set))
        if s_set and s_set <= q_set:
            return 0.85 + 0.12 * (len(s_set) / len(q_set))
        if len(q_key) >= 4 and q_key in s_key:
            return 0.78 + 0.15 * (len(q_key) / len(s_key))
        if len(s_key) >= 4 and s_key in q_key:
            return 0.78 + 0.15 * (len(s_key) / len(q_key))

        ratio = SequenceMatcher(None, q_key, s_key).ratio()
        if ratio >= 0.66:
            return 0.55 + 0.28 * ratio
        if q_set & s_set:
            jaccard = len(q_set & s_set) / len(q_set | s_set)
            if jaccard >= 0.5:
                return 0.4 + 0.35 * jaccard
        return 0.0

    def _ranked_playlists(self, name: str) -> list[tuple[float, dict]]:
        clean = " ".join(str(name or "").split())[:120]
        if not clean:
            return []
        with self._lock:
            rows = self._conn.execute("SELECT * FROM playlists").fetchall()
        scored: list[tuple[float, dict]] = []
        for row in rows:
            playlist = self._playlist_from_row(row)
            score = self.playlist_match_score(clean, playlist["name"])
            if score >= 0.72:
                scored.append((score, playlist))
        scored.sort(key=lambda item: (-item[0], item[1]["name"].casefold()))
        return scored

    def find_playlists(self, name: str, limit: int = 5) -> list[dict]:
        """Return plausible playlists for a misspelled or reworded name."""
        return [playlist for _, playlist in self._ranked_playlists(name)[: max(1, limit)]]

    def create_playlist(self, name: str, tracks: list[str] | None = None) -> dict:
        clean = " ".join(str(name or "").split())[:120]
        if not clean:
            raise ValueError("playlist name is required")
        clean_tracks = self._clean_track_list(tracks)
        now = time.time()
        existing = self.get_playlist(clean, fuzzy=False)
        with self._lock, self._conn:
            if existing:
                playlist_id = existing["id"]
                self._conn.execute(
                    "UPDATE playlists SET tracks=?, updated_at=? WHERE id=?",
                    (json.dumps(clean_tracks), now, playlist_id),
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

    def get_playlist(
        self, name: str, fuzzy: bool = True, min_score: float = 0.72
    ) -> dict | None:
        clean = " ".join(str(name or "").split())[:120]
        if not clean:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM playlists WHERE name = ? COLLATE NOCASE", (clean,)
            ).fetchone()
        if row:
            return self._playlist_from_row(row)
        ranked = self._ranked_playlists(clean)
        if not ranked:
            return None
        if not fuzzy:
            exact = [playlist for score, playlist in ranked if score >= 0.999]
            return exact[0] if len(exact) == 1 else None
        top_score, top = ranked[0]
        if top_score < min_score:
            return None
        if len(ranked) > 1 and top_score - ranked[1][0] < 0.08:
            return None
        return top

    def add_playlist_tracks(self, name: str, tracks: list[str]) -> dict:
        playlist = self.get_playlist(name, min_score=0.9)
        if playlist is None:
            matches = self.find_playlists(name)
            if matches:
                names = ", ".join(f"'{item['name']}'" for item in matches)
                raise ValueError(
                    f"I found more than one playlist matching '{name}': {names}. "
                    "Please use the exact name."
                )
            return self.create_playlist(name, tracks)
        merged = playlist["tracks"] + self._clean_track_list(tracks)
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
        playlist = self.get_playlist(name, min_score=0.9)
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
