from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class MediaIntent:
    """A deterministic media request parsed before the LLM gets involved.

    Local models are good at conversation but unreliable at choosing the right
    tool for short follow-ups such as "play the song" or "sounds not playing".
    The router only handles unambiguous media phrases; everything else falls
    through to the normal agent loop.
    """

    action: str
    query: str = ""
    count: int = 1
    audio_only: bool = True
    control: str = ""
    reason: str = ""
    shuffle: bool = False


_LEADING = (
    r"^\s*(?:(?:please|kindly|hey|ok(?:ay)?|jarvis|so)[,\s]+)*"
)
_PLAY = re.compile(rf"{_LEADING}(?:play|put\s+on|stream)\b(.*)$", re.I | re.S)
_CONTROL = re.compile(
    rf"{_LEADING}(pause|resume|continue|unpause|stop|next|skip|previous|"
    rf"go\s+back|back|close|mute|unmute)\b(.*)$",
    re.I | re.S,
)
_STATUS = re.compile(
    r"\b(?:what(?:'s| is)\s+(?:playing|this)|what\s+(?:song|track|music)\b[^?]*\bplaying\b|"
    r"which\s+song|media\s+status|"
    r"is\s+(?:it|that|this)\s+playing|not\s+playing|no\s+sound|"
    r"can'?t\s+hear|cannot\s+hear|sound(?:s)?\s+(?:is|are)?\s*(?:off|gone|not)|"
    r"silent|muted|nothing\s+is\s+playing)\b",
    re.I,
)
_AUDIO_ONLY = re.compile(
    r"\b(?:only\s+audio|audio[ -]?only|just\s+audio|no\s+video|without\s+video|"
    r"switch\s+to\s+audio|audio\s+is\s+enough|audio\s+only\s+is\s+enough|"
    r"don'?t\s+need\s+(?:the\s+)?video)\b",
    re.I,
)
_REPEAT = re.compile(
    r"\b(?:earlier\s+(?:song|track|one)|previous\s+(?:song|track|one)|"
    r"last\s+(?:song|track|one)|that\s+song\s+again|same\s+song|"
    r"play\s+it\s+again|replay)\b",
    re.I,
)
_COLLECTION = re.compile(
    r"\b(?:all\s+(?:the\s+)?songs|songs\s+from|soundtracks?|album|"
    r"one\s+by\s+one|movie\s+songs)\b",
    re.I,
)
_ALL_SONGS_FROM = re.compile(
    r"\b(?:all\s+(?:the\s+)?songs|songs|soundtrack|album)\s+"
    r"(?:from|of|in)\s+(?:the\s+)?(?:movie|film|series)?\s*(.+)$",
    re.I | re.S,
)
_SONG_FROM = re.compile(
    r"\b(?:song|track|music)\s+(?:from|of|in)\s+"
    r"(?:the\s+)?(?:movie|film)\s+(.+)$",
    re.I | re.S,
)
_CHANNEL = re.compile(
    r"\b(?:band|channel|artist|singer)\s+(?:called\s+|named\s+)?"
    r"([A-Za-z0-9][A-Za-z0-9 &.'-]{1,80})\s*$",
    re.I,
)
_AUDIO_OF = re.compile(r"^(?:the\s+)?audio\s+(?:of|from)\s+(.+)$", re.I | re.S)
_VIDEO_OF = re.compile(r"^(?:the\s+)?video\s+(?:of|from)\s+(.+)$", re.I | re.S)
_QUESTION = re.compile(
    r"^\s*(?:what|which|who|whose|why|how|when|where|is|are|do|does|did|"
    r"can|could|would|should|tell\s+me)\b",
    re.I,
)
_COPULA = re.compile(r"\b(?:was|were|is|are|sounds?|looks?|felt|seems?)\b", re.I)
_MEDIA_WORDS = re.compile(
    r"\b(?:song|songs|music|track|tracks|playlist|album|soundtrack|melody|"
    r"tune|youtube|video|movie|film|podcast|audio|playing|paused|media)\b",
    re.I,
)
_VIDEO_WORDS = re.compile(
    r"\b(?:video|movie|film|trailer|teaser|episode|documentary)\b", re.I
)
_NON_MEDIA_ACTION = re.compile(
    r"\b(?:write|create|make|build|generate|save|add|remove|delete|rename|"
    r"research|open|run|install|update|download|upload|send|schedule|remind|"
    r"summari[sz]e|translate|list|show|find|search)\b",
    re.I,
)
_CONTROL_WORDS = {
    "pause": "pause",
    "resume": "play",
    "continue": "play",
    "unpause": "play",
    "stop": "stop",
    "next": "next",
    "skip": "next",
    "previous": "previous",
    "go back": "previous",
    "back": "previous",
    "close": "stop",
    "mute": "mute",
    "unmute": "unmute",
}
_NON_MEDIA_TARGET = re.compile(
    r"\b(?:page|tab|window|browser|timer|download|upload|record(?:ing)?|"
    r"camera|screen|app|application)\b",
    re.I,
)
_FILLER = {
    "me",
    "us",
    "the",
    "a",
    "an",
    "some",
    "please",
    "kindly",
    "song",
    "songs",
    "music",
    "track",
    "tracks",
    "audio",
    "video",
    "youtube",
    "on",
    "from",
    "of",
    "for",
}
_STOP_QUERY = {"", "it", "that", "this", "again", "now"}
_PLAYLIST_VERBS = re.compile(
    rf"{_LEADING}(?:play|start|put\s+on|stream|shuffle)\b(.*)$", re.I | re.S
)
_PLAYLIST_LEADING = {
    "the",
    "my",
    "our",
    "a",
    "an",
    "this",
    "that",
    "called",
    "named",
    "titled",
    "please",
    "jarvis",
    "for",
    "to",
    "me",
    "us",
    "with",
    "on",
    "in",
    "at",
    "by",
    "and",
    "from",
    "of",
    "songs",
    "song",
    "tracks",
    "track",
    "music",
    "audio",
    "all",
    "every",
    "everything",
}
_PLAYLIST_TAIL = re.compile(
    r"\b(?:on|with|in)\s+(?:shuffle|random|repeat|loop)\b.*$", re.I
)
_PLAYLIST_CONJUNCTION = re.compile(
    r"\b(?:and|then)\s+(?:play|start|shuffle|repeat|loop)\b", re.I
)


def _strip_playlist_filler(value: str) -> str:
    text = _clean(value)
    text = re.sub(
        r"^(?:all\s+(?:the\s+)?songs?\s+from\s+)?", "", text, flags=re.I
    )
    text = _PLAYLIST_TAIL.sub("", text)
    text = _PLAYLIST_CONJUNCTION.split(text, maxsplit=1)[0]
    tokens = _clean(text).split()
    while tokens and tokens[0].lower().strip(",.;:!?\"'") in _PLAYLIST_LEADING:
        tokens.pop(0)
    while tokens and tokens[-1].lower().strip(",.;:!?\"'") in {"and", "please"}:
        tokens.pop()
    return " ".join(tokens)


def _playlist_request(text: str) -> tuple[bool, str, bool]:
    """Return ``(matched, name, shuffle)`` for an explicit playlist request."""
    if not re.search(r"\bplaylists?\b", text, re.I):
        return False, "", False
    match = _PLAYLIST_VERBS.match(text)
    if not match:
        return False, "", False
    body = _clean(match.group(1))
    shuffle = bool(re.search(r"\bshuffle\b", text, re.I))
    playlist_hit = re.search(r"\bplaylists?\b", body, re.I)
    if playlist_hit is None:
        return False, "", False
    before_playlist = body[: playlist_hit.start()]
    # "Play the song X and add it to my playlist" is a song request with a
    # follow-on playlist edit, not a request to play the playlist itself.
    if re.search(
        r"\b(?:add|save|put|queue|include|create|make)\b", before_playlist, re.I
    ):
        return False, "", False
    parts = re.split(r"\bplaylists?\b", body, maxsplit=1, flags=re.I)
    before = _clean(parts[0]) if parts else ""
    after = _clean(parts[1]) if len(parts) > 1 else ""
    after = re.sub(
        r"^(?:which|that)\s+(?:is|was|has\s+been)\s+"
        r"(?:saved|stored)\s+as\s+",
        "",
        after,
        flags=re.I,
    )
    after = re.sub(r"^(?:saved|stored)\s+as\s+", "", after, flags=re.I)
    after = re.sub(
        r"^(?:which|that)\s+(?:has|have|had)\s+been\s+"
        r"(?:called|named|titled)\s+",
        "",
        after,
        flags=re.I,
    )
    after = re.sub(r"^(?:which|that)\s+(?:is|was)\s+", "", after, flags=re.I)
    after = re.sub(r"^(?:called|named|titled)\s+", "", after, flags=re.I)
    if re.match(r"^(?:which|that)\b", after, re.I) or re.match(
        r"^(?:saved|stored)\s+(?:in|on|at|inside)\b", after, re.I
    ) or re.match(
        r"^(?:in|on|at|inside|from)\s+(?:the\s+)?"
        r"(?:backend|system|database|computer|app|server)\b",
        after,
        re.I,
    ):
        after = ""
    after_name = _strip_playlist_filler(after)
    if after_name:
        return True, after_name, shuffle
    return True, _strip_playlist_filler(before), shuffle


def _clean(value: str) -> str:
    return " ".join(str(value or "").split()).strip(" \t\n\r,.;:!?\"'“”‘’")


def _strip_filler(value: str) -> str:
    tokens = _clean(value).split()
    while tokens:
        head = tokens[0].lower().strip(",.;:!?")
        if head in _FILLER:
            tokens.pop(0)
            continue
        break
    return " ".join(tokens)


def _title_from(value: str) -> str:
    """Keep the movie/album name and drop the explanatory tail."""
    text = _clean(value)
    text = re.split(
        r"\b(?:which|that|who|acted|starring|featuring|with|one\s+by\s+one)\b",
        text,
        maxsplit=1,
        flags=re.I,
    )[0]
    return _clean(text)


def _query_from_rest(rest: str, last_query: str) -> tuple[str, int, bool, str]:
    """Return ``(query, count, audio_only, reason)`` for a play request."""
    raw = _clean(rest)
    raw = re.split(
        r"\b(?:and|then)\s+(?:add|save|put|create|make|queue|download)\b",
        raw,
        maxsplit=1,
        flags=re.I,
    )[0]
    lower = raw.lower()
    audio_only = not bool(_VIDEO_WORDS.search(raw))

    channel = _CHANNEL.search(raw)
    if channel:
        name = _clean(channel.group(1))
        if name:
            return f"{name} songs", 5, True, "channel"

    all_songs = _ALL_SONGS_FROM.search(raw)
    if all_songs:
        title = _title_from(all_songs.group(1))
        if title.lower() in {"movie", "movies", "film", "films"}:
            title = ""
        query = f"{title} movie songs" if title else "movie songs"
        return query, 5, True, "collection"

    single_song = _SONG_FROM.search(raw)
    if single_song:
        title = _title_from(single_song.group(1))
        query = f"{title} movie song" if title else "movie song"
        return query, 1, True, "song_from_movie"

    audio_of = _AUDIO_OF.match(raw)
    if audio_of:
        inner = _clean(audio_of.group(1))
        if re.search(r"\b(?:earlier|previous|last)\b", inner, re.I) and last_query:
            return last_query, 1, True, "repeat"
        return inner, 1, True, "audio_of"

    video_of = _VIDEO_OF.match(raw)
    if video_of:
        inner = _clean(video_of.group(1))
        if re.search(r"\b(?:earlier|previous|last)\b", inner, re.I) and last_query:
            return last_query, 1, False, "repeat"
        return inner, 1, False, "video_of"

    if _REPEAT.search(raw) or (
        re.search(r"\b(?:earlier|previous|last)\b", lower) and last_query
    ):
        return last_query, 1, audio_only, "repeat"

    query = _strip_filler(raw)
    if query.lower() in _STOP_QUERY:
        return "", 1, audio_only, "empty"
    count = 5 if _COLLECTION.search(raw) else 1
    return query, count, audio_only, "query"


def classify_media_request(
    text: str,
    history: list[dict] | None = None,
    *,
    last_query: str = "",
    media_active: bool = False,
) -> MediaIntent | None:
    """Parse a clear media request, or return ``None`` to use the LLM."""
    clean = _clean(text)
    if not clean:
        return None

    # "Sounds not playing" is a status question, not a request to play.
    if _STATUS.search(clean) and not _PLAY.match(clean):
        return MediaIntent(action="status", reason="status")

    if _AUDIO_ONLY.search(clean):
        if last_query:
            return MediaIntent(
                action="play",
                query=last_query,
                count=1,
                audio_only=True,
                reason="audio_only",
            )
        return MediaIntent(
            action="clarify",
            reason="audio_only",
            query="Which song should I switch to audio only?",
        )

    control = _CONTROL.match(clean)
    if control:
        word = re.sub(r"\s+", " ", control.group(1).lower())
        rest = _strip_filler(control.group(2))
        action = _CONTROL_WORDS.get(word, "")
        media_words = bool(_MEDIA_WORDS.search(clean))
        # Without a media object, words such as "next" or "stop" usually refer
        # to the page/app being used (for example "next page" or "stop the
        # timer"). Only claim those when media is actually involved.
        if action:
            if _NON_MEDIA_TARGET.search(rest):
                action = ""
            elif not media_words:
                if word == "close":
                    action = ""
                elif word in {"back", "go back"} and re.match(r"^to\b", rest):
                    action = ""
                elif rest and not media_active:
                    action = ""
        if action:
            return MediaIntent(
                action="control",
                control=action,
                reason="control",
            )

    playlist_matched, playlist_name, shuffle = _playlist_request(clean)
    if playlist_matched:
        if not playlist_name:
            return MediaIntent(
                action="clarify",
                query="Which playlist should I play?",
                reason="playlist",
            )
        return MediaIntent(
            action="playlist",
            query=playlist_name,
            shuffle=shuffle,
            reason="playlist",
        )

    play = _PLAY.match(clean)
    if play:
        rest = _clean(play.group(1))
        lower_rest = rest.lower()
        if lower_rest.startswith(("next", "skip")):
            return MediaIntent(action="control", control="next", reason="control")
        if lower_rest.startswith(("previous", "go back", "back")):
            return MediaIntent(action="control", control="previous", reason="control")
        query, count, audio_only, reason = _query_from_rest(rest, last_query)
        if not query and re.search(r"\bmusic\b", rest, re.I) and not re.search(
            r"\bsongs?\b", rest, re.I
        ):
            query = "music"
        if not query:
            if media_active:
                return MediaIntent(action="control", control="play", reason="resume")
            if last_query:
                return MediaIntent(
                    action="play",
                    query=last_query,
                    count=1,
                    audio_only=audio_only,
                    reason="repeat",
                )
            return MediaIntent(
                action="clarify",
                query="What should I play?",
                reason="empty",
            )
        return MediaIntent(
            action="play",
            query=query,
            count=count,
            audio_only=audio_only,
            reason=reason,
        )

    # A short media follow-up such as "Flaming song from the movies." has no
    # verb. Only use it when the previous assistant turn was about media and the
    # sentence is not a question or an opinion. Requests that name another
    # action (create a playlist, write a report, open the video) stay with the
    # normal agent/tool loop.
    if _NON_MEDIA_ACTION.search(clean):
        return None
    if history and _MEDIA_WORDS.search(clean) and not _QUESTION.match(clean):
        previous = str((history[-1] or {}).get("content") or "")
        if (
            (history[-1] or {}).get("role") == "assistant"
            and _MEDIA_WORDS.search(previous)
            and not _COPULA.search(clean)
            and len(clean.split()) <= 16
        ):
            return MediaIntent(
                action="play",
                query=clean,
                count=1,
                audio_only=True,
                reason="followup",
            )

    return None
