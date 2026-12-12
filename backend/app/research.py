from __future__ import annotations

import asyncio
import csv
import html
import ipaddress
import json
import re
import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, quote, quote_plus, unquote, urlparse

import httpx

from .access import access, display_path
from .config import config
from .documents import (
    clean_document_text,
    detect_format,
    extract_path,
    plan_named_document,
    save_document,
    DocumentPlan,
)
from .overlay import overlay
from .providers import get_provider

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SKIP_DOMAINS = {
    "facebook.com",
    "instagram.com",
    "pinterest.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "threads.net",
}
BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}
SKIP_TAGS = {
    "aside",
    "button",
    "canvas",
    "footer",
    "form",
    "header",
    "iframe",
    "menu",
    "nav",
    "noscript",
    "script",
    "style",
    "svg",
    "template",
}

_RESEARCH_WORDS = re.compile(
    r"(?i)\b("
    r"research|r\s*&\s*d|literature\s+review|due\s+diligence|"
    r"competitive\s+analysis|market\s+analysis|white\s*paper|"
    r"deep\s+dive|investigate|investigation|evidence\s+review"
    r")\b"
)
_ANALYSIS_WORDS = re.compile(
    r"(?i)\b(analy[sz]e|analysis|study|report|brief|memo|findings|"
    r"recommendations|assessment|evaluation)\b"
)
_PLAY_OR_OPEN = re.compile(r"(?i)^\s*(play|pause|resume|skip|stop|open|launch|show)\b")
_LOCAL_DATA_REF = re.compile(
    r"(?i)(?:"
    r"\.(?:csv|tsv|jsonl?|sqlite3?|db|xlsx?|ods|pdf|docx|toml|ya?ml)\b"
    r"|\b(?:this|the|my|attached|local)\s+"
    r"(?:csv|tsv|file|dataset|database|spreadsheet|pdf|docx|json|data)\b"
    r")"
)

_LEADING = re.compile(
    r"(?is)^\s*(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|"
    r"i\s+want\s+you\s+to\s+|i\s+need\s+you\s+to\s+)?"
)
_TOPIC_PATTERNS = (
    re.compile(
        r"(?is)^\s*(?:do|perform|conduct|run|start|make|prepare|produce|write|create|generate)\s+"
        r"(?:me\s+)?(?:a\s+|an\s+|the\s+)?"
        r"(?:proper\s+|detailed\s+|thorough\s+|deep\s+|quick\s+|competitive\s+|"
        r"market\s+|critical\s+|independent\s+|full\s+|short\s+|brief\s+|"
        r"technical\s+|financial\s+|comparative\s+)?"
        r"(?:r\s*&\s*d\s+)?(?:research|analysis|study|report|brief|white\s*paper)\s+"
        r"(?:on|about|into|regarding|covering|of)\s+(.+)$"
    ),
    re.compile(
        r"(?is)^\s*(?:research|investigate|study|analy[sz]e|examine|explore|review)\s+"
        r"(.+)$"
    ),
    re.compile(
        r"(?is)^\s*(?:do|perform|conduct|run)\s+(?:a\s+|an\s+|the\s+)?"
        r"(?:competitive\s+|market\s+|critical\s+|independent\s+|full\s+|"
        r"short\s+|brief\s+|technical\s+|financial\s+|comparative\s+)?"
        r"(?:r\s*&\s*d\s+)?(?:analysis|study|review)\s+(?:of|on|about)\s+(.+)$"
    ),
)
_TRAILING_REQUEST = re.compile(
    r"(?is)\s+(?:and|then)\s+(?:"
    r"(?:write|create|produce|prepare|generate|make|email|send|export|"
    r"deliver|share)\b.*$"
    r"|save\s+(?:it|the|this|that|a|an|report|document|file|as|to|in)\b.*$"
    r"|(?:put|store)\s+(?:it|the|this|that|report|document|file)\b.*$"
    r")"
)
_TRAILING_FORMAT = re.compile(
    r"(?i)\s+(?:in|as|using|to|into)\s+(?:a\s+|an\s+|the\s+)?"
    r"(?:markdown|md|text|txt|html|pdf|docx|word|odt|rtf)\b.*$"
)
_TRAILING_SAVE = re.compile(
    r"(?i)\s+(?:and\s+)?(?:save|write|put|store|export)\s+(?:it\s+)?"
    r"(?:as|to|in)\s+.+$"
)


def is_local_data_request(text: str) -> bool:
    """True when the request points at a local file, dataset, or database."""
    return bool(_LOCAL_DATA_REF.search(text or ""))


_DELEGATION_REF = re.compile(
    r"(?i)(?:\bdelegat(?:e|ion)(?:_task)?\b"
    r"|\b(?:use|ask|have|let)\s+(?:the\s+)?"
    r"(?:research|document|media|app|data)\s+agent\b)"
)


def is_delegation_request(text: str) -> bool:
    """True when the user explicitly asks a specialist agent to do the job."""
    return bool(_DELEGATION_REF.search(text or ""))


_DATA_EXTENSIONS = (
    r"csv|tsv|jsonl?|sqlite3?|db|xlsx?|ods|parquet|pdf|docx|txt|md"
)
_DATA_PATH_RE = re.compile(
    rf"(?i)(?:\"([^\"]+\.(?:{_DATA_EXTENSIONS}))\""
    rf"|'([^']+\.(?:{_DATA_EXTENSIONS}))'"
    rf"|((?:~|/)[^\s\"'`<>]+\.(?:{_DATA_EXTENSIONS}))"
    rf"|([^\s\"'`<>;,!?()\[\]]+\.(?:{_DATA_EXTENSIONS})))"
)


def extract_data_path(text: str) -> str:
    """Find the local source file mentioned in a request.

    Source-data extensions win over report/output extensions, so "analyse
    sales.csv and save it as report.pdf" picks the CSV.
    """
    source_suffixes = {
        "csv",
        "tsv",
        "json",
        "jsonl",
        "sqlite",
        "sqlite3",
        "db",
        "xlsx",
        "xls",
        "ods",
        "parquet",
    }
    candidates: list[str] = []
    for match in _DATA_PATH_RE.finditer(text or ""):
        raw = next((group for group in match.groups() if group), "").strip()
        if not raw or "://" in raw or raw.lower().startswith("www."):
            continue
        located = access.locate(raw, kind="file")
        wanted = Path(raw).name.lower()
        exact = [item for item in located if item.name.lower() == wanted]
        if exact:
            chosen = str(exact[0])
        else:
            direct = Path(raw).expanduser()
            chosen = str(direct) if direct.exists() else raw
        candidates.append(chosen)
    for candidate in candidates:
        suffix = Path(candidate).suffix.lower().lstrip(".")
        if suffix in source_suffixes:
            return candidate
    return candidates[0] if candidates else ""


def is_research_request(text: str) -> bool:
    """True for deep research / R&D requests that should produce a report."""
    raw = (text or "").strip()
    if not raw or _PLAY_OR_OPEN.search(raw):
        return False
    # "Analyze this CSV and write a report" is a local-data task, not web
    # research. The normal tool loop can inspect the file and create a report.
    # Only an explicit "web/online research" request overrides that.
    if is_local_data_request(raw) and not re.search(
        r"(?i)\b(?:web|online|internet)\s+(?:research|search)\b", raw
    ):
        return False
    if _RESEARCH_WORDS.search(raw):
        return True
    # "Analyze X and write a report" is research-shaped. A plain "write a
    # report" is handled by the normal document flow instead.
    if re.search(r"(?i)\b(analy[sz]e|assessment|evaluation)\b", raw) and _ANALYSIS_WORDS.search(raw):
        return True
    return False


def extract_topic(text: str) -> str:
    raw = " ".join((text or "").split()).strip()
    if not raw:
        return ""
    value = _LEADING.sub("", raw)
    topic = ""
    for pattern in _TOPIC_PATTERNS:
        match = pattern.search(value)
        if match:
            topic = match.group(1)
            break
    if not topic:
        topic = value
    topic = _TRAILING_REQUEST.sub("", topic, count=1)
    topic = _TRAILING_FORMAT.sub("", topic, count=1)
    topic = _TRAILING_SAVE.sub("", topic, count=1)
    topic = re.sub(r"(?i)^\s*(?:the|a|an)\s+", "", topic)
    topic = topic.strip(" .,:;!?\"'`\n\t")
    return (topic or value)[:240]


def extract_format(text: str, default: str = "docx") -> str:
    path = extract_path(text)
    suffix = Path(path).suffix if path else ""
    if suffix:
        detected = detect_format(text, suffix)
        return detected
    # detect_format defaults to docx for report-like requests, which is what we
    # want here too. It returns md for notes/summaries.
    detected = detect_format(text)
    return detected or default


def _safe_public_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
    )


async def _run(args: list[str], timeout: float = 20) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"Timed out after {timeout:.0f}s"
    return (
        proc.returncode or 0,
        out.decode("utf-8", "replace").strip(),
        err.decode("utf-8", "replace").strip(),
    )


def _html_text(fragment: str) -> str:
    fragment = re.sub(r"<!--.*?-->", "", fragment, flags=re.S)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(fragment)).strip()


def _clean_result_url(raw: str) -> str:
    raw = raw.strip()
    raw = re.sub(r"\s*[›>]\s*", "/", raw)
    raw = raw.replace(" ", "")
    if raw.startswith("//"):
        raw = "https:" + raw
    if raw.startswith("/l/?"):
        raw = "https://duckduckgo.com" + raw
    parsed = urlparse(raw)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return raw


def _query_tokens(query: str) -> list[str]:
    return [w for w in re.findall(r"[\w'-]+", query.lower()) if len(w) > 2]


def _parse_brave(html_text: str, query: str, limit: int = 6) -> list[dict]:
    tokens = _query_tokens(query)
    positions = [m.start() for m in re.finditer(r'class="title search-snippet-title', html_text)]
    results: list[dict] = []
    seen: set[str] = set()
    for pos in positions:
        anchor_start = html_text.rfind("<a ", 0, pos)
        anchor_end = html_text.find("</a>", pos)
        if anchor_start == -1 or anchor_end == -1:
            continue
        block = html_text[anchor_start:anchor_end]
        urls = re.findall(r'class="snippet-url[^"]*"[^>]*>(.*?)</cite>', block, re.S)
        url = _clean_result_url(_html_text(urls[-1])) if urls else ""
        tag = html_text[pos : html_text.find(">", pos) + 1]
        match = re.search(r'title="([^"]*)"', tag)
        title = _html_text(match.group(1)) if match else ""
        snippet = ""
        snippet_start = html_text.find('class="content desktop-default-regular', anchor_end)
        if snippet_start != -1:
            start = html_text.find(">", snippet_start) + 1
            end = html_text.find("</div>", start)
            snippet = _html_text(html_text[start:end])
        if not title or not url or url in seen:
            continue
        haystack = f"{title} {url} {snippet}".lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        seen.add(url)
        results.append({"title": title, "url": url, "snippet": snippet[:500]})
        if len(results) >= limit:
            break
    return results


def _parse_ddg(html_text: str, query: str, limit: int = 6) -> list[dict]:
    tokens = _query_tokens(query)
    results: list[dict] = []
    seen: set[str] = set()
    pattern = re.compile(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.S,
    )
    for match in pattern.finditer(html_text):
        url = _clean_result_url(html.unescape(match.group(1)))
        title = _html_text(match.group(2))
        if not url or not title or url in seen:
            continue
        tail = html_text[match.end() : match.end() + 6000]
        snippet_match = re.search(
            r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
            tail,
            re.S,
        )
        snippet = _html_text(snippet_match.group(1)) if snippet_match else ""
        haystack = f"{title} {url} {snippet}".lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        seen.add(url)
        results.append({"title": title, "url": url, "snippet": snippet[:500]})
        if len(results) >= limit:
            break
    return results


async def search_web(query: str, limit: int = 6) -> list[dict]:
    """Search Brave and fall back to DuckDuckGo's HTML endpoint."""
    query = " ".join((query or "").split())
    if not query:
        return []
    curl = [
        "curl",
        "-sL",
        "--compressed",
        "--max-time",
        "18",
        "-A",
        USER_AGENT,
        "-H",
        "Accept-Language: en-US,en;q=0.9",
    ]
    brave_url = "https://search.brave.com/search?q=" + quote_plus(query) + "&source=web"
    code, out, _ = await _run([*curl, brave_url], timeout=22)
    if code == 0 and out:
        results = _parse_brave(out, query, limit=limit)
        if results:
            return results
    ddg_url = "https://html.duckduckgo.com/html/?q=" + quote_plus(query)
    code, out, _ = await _run([*curl, ddg_url], timeout=22)
    if code == 0 and out:
        return _parse_ddg(out, query, limit=limit)
    return []


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title: list[str] = []
        self._h1: list[str] = []
        self._in_h1 = False
        self._meta_description = ""
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
        elif tag == "h1":
            self._in_h1 = True
        elif tag == "meta":
            values = {key.lower(): (value or "") for key, value in attrs}
            name = values.get("name", "").lower() or values.get("property", "").lower()
            if name in {"description", "og:description"} and not self._meta_description:
                self._meta_description = values.get("content", "")
        if tag in BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
        elif tag == "h1":
            self._in_h1 = False
        if tag in BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title.append(data)
            return
        if self._in_h1:
            self._h1.append(data)
        self._parts.append(data)

    @property
    def title(self) -> str:
        title = _html_text(" ".join(self._title))
        if not title:
            title = _html_text(" ".join(self._h1))
        return title[:240]

    @property
    def description(self) -> str:
        return _html_text(self._meta_description)[:600]

    @property
    def text(self) -> str:
        raw = "".join(self._parts).replace("\r", "\n").replace("\u00a0", " ")
        lines = []
        for line in raw.splitlines():
            line = re.sub(r"[ \t]+", " ", line).strip()
            if not line:
                continue
            if line.lower() in {"advertisement", "skip to content", "menu", "search"}:
                continue
            if len(line) < 2 and not line.isdigit():
                continue
            lines.append(line)
        text = "\n".join(lines)
        text = re.sub(r"\n{3,}", "\n\n", text)
        if self.description and self.description.lower() not in text.lower():
            text = self.description + "\n\n" + text
        return text.strip()


def extract_html_text(markup: str) -> tuple[str, str]:
    """Return (title, readable text) for an HTML document."""
    parser = _HTMLTextExtractor()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:
        # Malformed HTML should not abort a research run.
        pass
    return parser.title, parser.text


async def fetch_url(url: str, max_chars: int = 6000) -> dict:
    """Fetch one page and return its title and readable text.

    The helper is intentionally conservative: only public http(s) URLs are
    fetched, response bodies are bounded, and PDFs are converted with
    ``pdftotext`` when available.
    """
    if not _safe_public_url(url):
        return {"url": url, "title": "", "text": "", "error": "URL is not a public http(s) page"}
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(25.0, connect=8.0),
            follow_redirects=True,
            headers=headers,
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
            content_type = (response.headers.get("content-type") or "").lower()
            final_url = str(response.url)
            if not _safe_public_url(final_url):
                return {
                    "url": final_url,
                    "title": "",
                    "text": "",
                    "error": "Redirected to a non-public address",
                }
            body = response.content
    except Exception as exc:
        return {"url": url, "title": "", "text": "", "error": str(exc)}

    if len(body) > 3_000_000:
        body = body[:3_000_000]
    path_suffix = Path(urlparse(final_url).path).suffix.lower()
    if "pdf" in content_type or path_suffix == ".pdf":
        extracted = await _pdf_bytes_to_text(body)
        return {
            "url": final_url,
            "title": Path(urlparse(final_url).path).name,
            "text": extracted[:max_chars],
            "error": "" if extracted else "Could not extract text from PDF",
        }
    if "json" in content_type:
        try:
            text = json.dumps(json.loads(body.decode("utf-8", "replace")), indent=2, ensure_ascii=False)
        except Exception:
            text = body.decode("utf-8", "replace")
        return {"url": final_url, "title": "", "text": text[:max_chars], "error": ""}
    if "html" in content_type or "xml" in content_type or not content_type:
        markup = body.decode(response.encoding or "utf-8", "replace")
        title, text = extract_html_text(markup)
        return {"url": final_url, "title": title, "text": text[:max_chars], "error": "" if text else "No readable text"}
    text = body.decode(response.encoding or "utf-8", "replace")
    return {"url": final_url, "title": "", "text": text[:max_chars], "error": ""}


async def _pdf_bytes_to_text(body: bytes) -> str:
    if not body:
        return ""
    try:
        with tempfile.NamedTemporaryFile(prefix="jarvis-research-", suffix=".pdf", delete=False) as handle:
            handle.write(body)
            path = Path(handle.name)
        try:
            code, out, err = await _run(["pdftotext", "-layout", str(path), "-"], timeout=40)
        finally:
            path.unlink(missing_ok=True)
        return out if code == 0 else ""
    except Exception:
        return ""


def _domain(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _source_priority(result: dict) -> int:
    host = _domain(result.get("url", ""))
    if not host:
        return 50
    if any(host == blocked or host.endswith("." + blocked) for blocked in SKIP_DOMAINS):
        return 1000
    # Government, academic, standards, and major reference sites are usually
    # worth fetching before SEO listicles.
    if host.endswith(".gov") or host.endswith(".edu"):
        return 0
    if host in {"arxiv.org", "nature.com", "science.org", "acm.org", "ieee.org", "who.int", "oecd.org"}:
        return 1
    if host in {"wikipedia.org", "britannica.com", "reuters.com", "apnews.com", "bbc.com", "npr.org"}:
        return 2
    return 10


def _query_plan(topic: str) -> list[str]:
    topic = topic.strip()
    return [
        topic,
        f"{topic} analysis report",
        f"{topic} latest developments 2026",
        f"{topic} challenges risks limitations",
    ]


async def gather_sources(
    topic: str,
    max_sources: int = 5,
    on_progress: Callable[[str], Awaitable[None]] | None = None,
) -> list[dict]:
    """Search, fetch, and return readable sources with text extracts."""
    max_sources = max(1, min(8, int(max_sources or 5)))
    candidates: list[dict] = []
    seen: set[str] = set()
    for index, query in enumerate(_query_plan(topic), start=1):
        if on_progress:
            await on_progress(f"Searching the web ({index}/4): {query[:90]}")
        try:
            results = await search_web(query, limit=6)
        except Exception:
            results = []
        for result in results:
            url = str(result.get("url") or "")
            if not url or url in seen or not _safe_public_url(url):
                continue
            host = _domain(url)
            if any(host == blocked or host.endswith("." + blocked) for blocked in SKIP_DOMAINS):
                continue
            seen.add(url)
            candidates.append(result)
        # A first query often returns enough good pages; the variants improve
        # coverage when the topic is broad.
        if len(candidates) >= max_sources * 4:
            break

    if not candidates:
        return []
    candidates.sort(key=_source_priority)
    candidates = [item for item in candidates if _source_priority(item) < 1000]

    # Prefer one page per domain, then allow a second. This avoids spending the
    # whole source budget on several posts from the same SEO-heavy site.
    diverse: list[dict] = []
    domain_counts: dict[str, int] = {}
    for item in candidates:
        host = _domain(item.get("url", ""))
        if domain_counts.get(host, 0) >= 1:
            continue
        diverse.append(item)
        domain_counts[host] = 1
    for item in candidates:
        if any(item is chosen for chosen in diverse):
            continue
        host = _domain(item.get("url", ""))
        if domain_counts.get(host, 0) >= 2:
            continue
        diverse.append(item)
        domain_counts[host] = domain_counts.get(host, 0) + 1
    candidates = diverse

    if on_progress:
        await on_progress(f"Reading {min(len(candidates), max_sources * 2)} candidate sources")
    semaphore = asyncio.Semaphore(4)

    async def fetch_one(item: dict) -> dict | None:
        async with semaphore:
            try:
                page = await fetch_url(str(item["url"]), max_chars=2400)
            except Exception as exc:
                return None
        text = str(page.get("text") or "").strip()
        if len(text) < 300:
            return None
        return {
            "title": str(page.get("title") or item.get("title") or item["url"]),
            "url": str(page.get("url") or item["url"]),
            "snippet": str(item.get("snippet") or ""),
            "text": text,
        }

    fetched = await asyncio.gather(
        *(fetch_one(item) for item in candidates[: max_sources * 3]),
        return_exceptions=True,
    )
    sources: list[dict] = []
    for item in fetched:
        if isinstance(item, dict) and item.get("text"):
            sources.append(item)
            if len(sources) >= max_sources:
                break
    return sources


def _history_for_prompt(history: list[dict] | None) -> list[dict]:
    out: list[dict] = []
    for message in (history or [])[-8:]:
        role = str(message.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        content = " ".join(str(message.get("content") or "").split())
        if not content:
            continue
        out.append({"role": role, "content": content[:700]})
    return out


def build_research_messages(
    topic: str,
    sources: list[dict],
    history: list[dict] | None = None,
) -> list[dict]:
    now = datetime.now()
    source_blocks = []
    for index, source in enumerate(sources, start=1):
        source_blocks.append(
            f"[{index}] {source.get('title') or 'Untitled'}\n"
            f"URL: {source.get('url')}\n"
            f"{source.get('text', '')[:2400]}"
        )
    source_text = "\n\n".join(source_blocks) if source_blocks else (
        "No web sources could be fetched. Clearly state that the report is based on "
        "the model's general knowledge and should be verified before use."
    )
    system = (
        "You are a senior research analyst preparing a rigorous R&D report for a "
        "technical decision-maker. You separate evidence from inference, call out "
        "conflicting claims, and never invent statistics or sources. "
        f"Today is {now.strftime('%A, %d %B %Y')}.\n"
        "Output only the finished report in Markdown. Do not include a preamble or "
        "a statement that you are an AI."
    )
    user = (
        f"Research topic: {topic}\n\n"
        "Write a complete, decision-useful research report. Use this structure:\n"
        "# <specific title>\n"
        "## Executive summary (3-5 sentences, including the bottom line)\n"
        "## Research question and scope\n"
        "## Method and sources\n"
        "## Key findings (specific, with citations)\n"
        "## Analysis and implications\n"
        "## Risks, limitations, and conflicting evidence\n"
        "## Recommendations (prioritised and actionable)\n"
        "## References\n\n"
        "Rules:\n"
        "- Cite factual claims with [1], [2], etc., matching the sources below.\n"
        "- Distinguish evidence from your own inference.\n"
        "- Include concrete details, trade-offs, and uncertainty where relevant.\n"
        "- If the sources disagree, say so explicitly.\n"
        "- In References, list every source number with its title and URL.\n"
        "- Do not invent sources, numbers, or quotations.\n"
        "- Aim for roughly 1,200 to 2,200 words; do not pad.\n\n"
        "Sources:\n"
        f"{source_text}"
    )
    messages = [{"role": "system", "content": system}]
    messages.extend(_history_for_prompt(history))
    messages.append({"role": "user", "content": user})
    return messages


def _plain_markdown(text: str) -> str:
    value = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
    value = re.sub(r"[*_`>#]", "", value)
    value = re.sub(r"(?m)^\s*[-+]\s+", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def spoken_summary(content: str, topic: str, limit: int = 420) -> str:
    """Extract a short spoken summary, preferring the executive summary."""
    body = content or ""
    match = re.search(
        r"(?is)#{1,3}\s*executive\s+summary\s*\n(.*?)(?=\n#{1,3}\s|\Z)",
        body,
    )
    if not match:
        match = re.search(
            r"(?is)#{1,3}\s*(?:summary|key\s+findings)\s*\n(.*?)(?=\n#{1,3}\s|\Z)",
            body,
        )
    raw = match.group(1) if match else body
    plain = _plain_markdown(raw)
    sentences = re.split(r"(?<=[.!?])\s+", plain)
    summary = " ".join(sentence for sentence in sentences[:3] if sentence).strip()
    if len(summary) > limit:
        summary = summary[: limit - 1].rsplit(" ", 1)[0] + "…"
    if not summary:
        summary = f"The research report on {topic} is ready."
    return summary


def _parse_number(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    text = (
        text.replace(",", "")
        .replace("$", "")
        .replace("€", "")
        .replace("£", "")
        .replace("%", "")
        .strip()
    )
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return float(text)
    except ValueError:
        return None


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}"


def _profile_table(
    columns: list[str],
    rows: list[list[Any]],
    *,
    truncated: bool = False,
) -> str:
    columns = [str(column).strip() or f"column{index + 1}" for index, column in enumerate(columns)]
    rows = [list(row) for row in rows if row]
    if not columns or not rows:
        return ""
    lines = [
        f"Rows profiled: {len(rows):,}" + (" (truncated)" if truncated else ""),
        f"Columns ({len(columns)}): " + ", ".join(columns),
    ]
    numeric_columns: list[int] = []
    categorical_columns: list[int] = []
    for index, column in enumerate(columns):
        values = [
            str(row[index]).strip()
            for row in rows
            if index < len(row) and str(row[index]).strip() != ""
        ]
        numbers = [number for number in (_parse_number(value) for value in values) if number is not None]
        if values and len(numbers) >= max(1, int(len(values) * 0.8)):
            numeric_columns.append(index)
            lines.append(
                f"- {column} (numeric): count={len(numbers):,}, "
                f"missing={len(rows) - len(numbers):,}, "
                f"sum={_format_number(sum(numbers))}, "
                f"mean={_format_number(sum(numbers) / len(numbers))}, "
                f"min={_format_number(min(numbers))}, max={_format_number(max(numbers))}"
            )
        elif values:
            distinct = len(set(values))
            if 1 < distinct <= 30:
                categorical_columns.append(index)
            top = Counter(values).most_common(5)
            lines.append(
                f"- {column} (categorical): distinct={distinct:,}, "
                f"missing={len(rows) - len(values):,}; "
                + ", ".join(f"{value}={count:,}" for value, count in top)
            )

    for cat_index in categorical_columns:
        groups: dict[str, dict[int, float]] = {}
        for row in rows:
            key = str(row[cat_index]).strip() if cat_index < len(row) else ""
            if not key:
                continue
            bucket = groups.setdefault(key, {index: 0.0 for index in numeric_columns})
            for num_index in numeric_columns:
                if num_index < len(row):
                    number = _parse_number(row[num_index])
                    if number is not None:
                        bucket[num_index] += number
        for num_index in numeric_columns:
            ranked = sorted(
                (
                    (key, values[num_index])
                    for key, values in groups.items()
                ),
                key=lambda item: item[1],
                reverse=True,
            )[:6]
            if ranked:
                lines.append(
                    f"- {columns[num_index]} by {columns[cat_index]}: "
                    + "; ".join(
                        f"{key}={_format_number(total)}" for key, total in ranked
                    )
                )

    lines.append("Sample rows:")
    lines.append(" | ".join(columns))
    for row in rows[:5]:
        cells = [str(cell)[:120] for cell in row[: len(columns)]]
        lines.append(" | ".join(cells))
    return "\n".join(lines)


def _profile_csv(path: Path) -> str:
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        sample = handle.read(8192)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        except csv.Error:
            dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
        rows = list(csv.reader(handle, dialect))
    if not rows:
        return "The file is empty."
    columns = rows[0]
    data = rows[1:]
    truncated = len(data) > 5000
    return _profile_table(columns, data[:5000], truncated=truncated)


def _rows_from_mapping(items: list[dict], columns: list[str]) -> list[list[Any]]:
    return [[item.get(column, "") for column in columns] for item in items]


def _profile_json(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".jsonl":
        items = [
            json.loads(line)
            for line in text.splitlines()
            if line.strip()
        ]
    else:
        items = json.loads(text)
    if isinstance(items, dict):
        list_values = [value for value in items.values() if isinstance(value, list)]
        if len(items) == 1 and list_values:
            items = list_values[0]
        else:
            columns = [str(key) for key in items.keys()]
            return _profile_table(columns, [[items[key] for key in items.keys()]])
    if not isinstance(items, list):
        return f"JSON value type: {type(items).__name__}"
    if not items:
        return "The JSON array is empty."
    truncated = len(items) > 5000
    items = items[:5000]
    if all(isinstance(item, dict) for item in items):
        columns: list[str] = []
        for item in items:
            for key in item.keys():
                if str(key) not in columns:
                    columns.append(str(key))
        return _profile_table(
            columns,
            _rows_from_mapping(items, columns),
            truncated=truncated,
        )
    return _profile_table(["value"], [[item] for item in items], truncated=truncated)


def _profile_sqlite(path: Path) -> str:
    uri = f"file:{quote(str(path))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        if not tables:
            return "The SQLite database has no user tables."
        lines = ["Tables: "]
        for table in tables:
            quoted_table = table.replace('"', '""')
            try:
                count = conn.execute(
                    f'SELECT COUNT(*) FROM "{quoted_table}"'
                ).fetchone()[0]
                lines.append(f"- {table}: {count:,} row(s)")
            except sqlite3.Error:
                lines.append(f"- {table}")
        table = tables[0]
        quoted_table = table.replace('"', '""')
        columns = [
            row[1]
            for row in conn.execute(f'PRAGMA table_info("{quoted_table}")').fetchall()
        ]
        rows = conn.execute(
            f'SELECT * FROM "{quoted_table}" LIMIT 5000'
        ).fetchall()
        truncated = len(rows) >= 5000
        profile = _profile_table(columns, rows, truncated=truncated)
        if profile:
            lines.extend(["", f"First table profile: {table}", profile])
        return "\n".join(lines)
    finally:
        conn.close()


def profile_local_data(path: Path) -> str:
    """Return a deterministic, model-friendly profile of a local data file."""
    suffix = path.suffix.lower()
    try:
        if suffix in {".csv", ".tsv"}:
            return _profile_csv(path)
        if suffix in {".json", ".jsonl"}:
            return _profile_json(path)
        if suffix in {".sqlite", ".sqlite3", ".db"}:
            return _profile_sqlite(path)
    except Exception as exc:
        return f"Could not profile {path.name}: {type(exc).__name__}: {exc}"
    return ""


def build_calculation_appendix(profile: str) -> str:
    """Build an appendix from deterministic profile figures only."""
    lines = [
        line.strip()
        for line in (profile or "").splitlines()
        if line.strip().startswith("- ")
        and ("(numeric)" in line or " by " in line)
    ]
    if not lines:
        return ""
    return "\n".join(
        [
            "## Appendix: calculations",
            "",
            "Deterministic totals computed directly from the source file:",
            "",
            *lines,
            "",
            "These figures come from the profiler, not from model estimates.",
            "",
        ]
    )


def replace_data_appendix(content: str, profile: str) -> str:
    """Replace a model appendix with deterministic calculations."""
    appendix = build_calculation_appendix(profile)
    if not appendix:
        return content
    match = re.search(
        r"(?im)^(?:#{1,6}\s+.*\bappendix\b.*"
        r"|[^\n]*\bappendix\b[^\n]*\n[=\-]{3,}\s*)$",
        content,
    )
    if match:
        return content[: match.start()].rstrip() + "\n\n" + appendix
    return content.rstrip() + "\n\n" + appendix


def _humanize_data_name(path: Path) -> str:
    name = path.stem.replace("_", " ").replace("-", " ").strip()
    return name.title() if name else "Data"


def _default_data_title(path: Path) -> str:
    return f"{_humanize_data_name(path)} Analysis Report"


def _display_name(name: Any) -> str:
    text = str(name or "").replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else text


def _join_names(names: list[str]) -> str:
    values = [name for name in names if name]
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    if len(values) == 2:
        return f"{values[0]} and {values[1]}"
    return ", ".join(values[:-1]) + f", and {values[-1]}"


def _parse_data_profile(profile: str) -> dict[str, Any]:
    """Parse the profiler's compact text into structured report inputs."""
    info: dict[str, Any] = {
        "rows": None,
        "truncated": False,
        "columns": [],
        "numeric": [],
        "categorical": [],
        "grouped": [],
    }
    for raw in (profile or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Rows profiled:"):
            rest = line.split(":", 1)[1].strip()
            info["truncated"] = "(truncated)" in rest
            rows_text = rest.split("(", 1)[0].strip().replace(",", "")
            if rows_text.isdigit():
                info["rows"] = int(rows_text)
            continue
        if line.startswith("Columns (") and "):" in line:
            header = line.split(":", 1)[1].strip()
            info["columns"] = [column.strip() for column in header.split(",") if column.strip()]
            continue
        if not line.startswith("- "):
            continue
        body = line[2:].strip()
        if "(numeric):" in body:
            name, rest = body.split(" (numeric):", 1)
            fields: dict[str, str] = {}
            for part in rest.strip().split(", "):
                if "=" in part:
                    key, value = part.split("=", 1)
                    fields[key.strip().lower()] = value.strip()
            info["numeric"].append(
                {
                    "name": name.strip(),
                    "count": int(_parse_number(fields.get("count")) or 0),
                    "missing": _parse_number(fields.get("missing")),
                    "sum": _parse_number(fields.get("sum")),
                    "mean": _parse_number(fields.get("mean")),
                    "min": _parse_number(fields.get("min")),
                    "max": _parse_number(fields.get("max")),
                }
            )
            continue
        if "(categorical):" in body:
            name, rest = body.split(" (categorical):", 1)
            distinct_text, _, counts_text = rest.strip().partition(";")
            fields = {}
            for part in distinct_text.split(","):
                if "=" in part:
                    key, value = part.split("=", 1)
                    fields[key.strip().lower()] = value.strip()
            counts: dict[str, int] = {}
            for part in counts_text.split(","):
                if "=" not in part:
                    continue
                key, value_text = part.rsplit("=", 1)
                number = _parse_number(value_text)
                if number is not None:
                    counts[key.strip()] = int(number)
            info["categorical"].append(
                {
                    "name": name.strip(),
                    "distinct": int(_parse_number(fields.get("distinct")) or len(counts)),
                    "missing": _parse_number(fields.get("missing")),
                    "counts": counts,
                }
            )
            continue
        if " by " in body and ":" in body:
            label, values_text = body.split(":", 1)
            if " by " not in label:
                continue
            metric, dimension = label.split(" by ", 1)
            values: list[tuple[str, float]] = []
            for part in values_text.split(";"):
                if "=" not in part:
                    continue
                group, value_text = part.rsplit("=", 1)
                value = _parse_number(value_text)
                if value is not None:
                    values.append((group.strip(), value))
            if values:
                info["grouped"].append(
                    {
                        "metric": metric.strip(),
                        "dimension": dimension.strip(),
                        "values": values,
                    }
                )
    return info


def _group_extremes(
    groups: list[tuple[str, float]],
) -> tuple[list[str], float, list[str], float] | None:
    if not groups:
        return None
    high = max(value for _, value in groups)
    low = min(value for _, value in groups)
    highs = [name for name, value in groups if abs(value - high) < 1e-9]
    lows = [name for name, value in groups if abs(value - low) < 1e-9]
    return highs, high, lows, low


def _describe_group_extremes(
    groups: list[tuple[str, float]], metric: str, dimension: str
) -> str:
    extremes = _group_extremes(groups)
    if not extremes:
        return ""
    highs, high, lows, low = extremes
    if abs(high - low) < 1e-9:
        return (
            f"{_display_name(metric)} is equal across the profiled "
            f"{dimension} groups ({_format_number(high)})."
        )
    return (
        f"{_display_name(metric)} is highest for {_join_names(highs)} "
        f"({_format_number(high)}) and lowest for {_join_names(lows)} "
        f"({_format_number(low)})."
    )


def _grouped_by_dimension(grouped: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    dimensions: dict[str, list[dict[str, Any]]] = {}
    for item in grouped:
        dimensions.setdefault(str(item["dimension"]), []).append(item)
    return dimensions


def _cross_metric_comparisons(grouped: list[dict[str, Any]]) -> list[str]:
    sentences: list[str] = []
    for dimension, items in _grouped_by_dimension(grouped).items():
        if len(items) < 2:
            continue
        highest: dict[str, list[str]] = {}
        lowest: dict[str, list[str]] = {}
        for item in items:
            extremes = _group_extremes(item["values"])
            if not extremes:
                continue
            highs, high, lows, low = extremes
            if abs(high - low) < 1e-9:
                continue
            if len(highs) == 1:
                highest.setdefault(highs[0], []).append(str(item["metric"]))
            if len(lows) == 1:
                lowest.setdefault(lows[0], []).append(str(item["metric"]))
        for name, metrics in highest.items():
            if len(metrics) >= 2:
                sentences.append(
                    f"For {dimension}, {name} has the highest "
                    f"{_join_names(metrics)}."
                )
        for name, metrics in lowest.items():
            if len(metrics) >= 2:
                sentences.append(
                    f"For {dimension}, {name} has the lowest "
                    f"{_join_names(metrics)}."
                )
    return sentences


def _numeric_totals_sentence(item: dict[str, Any]) -> str:
    if item.get("sum") is None:
        return ""
    text = f"Total {item['name']} is {_format_number(item['sum'])}"
    details: list[str] = []
    if item.get("mean") is not None:
        details.append(f"mean {_format_number(item['mean'])}")
    if item.get("min") is not None and item.get("max") is not None:
        details.append(
            f"range {_format_number(item['min'])} to {_format_number(item['max'])}"
        )
    if item.get("missing") is not None and item["missing"] > 0:
        details.append(f"{int(item['missing']):,} missing")
    if details:
        text += " (" + "; ".join(details) + ")"
    return text + "."


def _build_executive_summary(info: dict[str, Any]) -> list[str]:
    lines = ["## Executive summary", ""]
    pieces: list[str] = []
    rows = info.get("rows")
    columns = info.get("columns") or []
    if rows is not None:
        text = f"The dataset contains {rows:,} profiled rows"
        if columns:
            text += f" across {len(columns)} columns"
        pieces.append(text + ".")
    else:
        pieces.append("The report profiles the local source file.")
    numeric = info.get("numeric") or []
    grouped = info.get("grouped") or []
    if numeric:
        primary = numeric[0]
        sentence = _numeric_totals_sentence(primary)
        if sentence:
            pieces.append(sentence)
        chosen = next(
            (item for item in grouped if item["metric"] == primary["name"]),
            grouped[0] if grouped else None,
        )
        if chosen:
            sentence = _describe_group_extremes(
                chosen["values"], chosen["metric"], chosen["dimension"]
            )
            if sentence:
                pieces.append(sentence)
        if len(numeric) > 1:
            second = numeric[1]
            sentence = _numeric_totals_sentence(second)
            if sentence:
                pieces.append(sentence)
            chosen = next(
                (item for item in grouped if item["metric"] == second["name"]),
                None,
            )
            if chosen:
                sentence = _describe_group_extremes(
                    chosen["values"], chosen["metric"], chosen["dimension"]
                )
                if sentence:
                    pieces.append(sentence)
    else:
        pieces.append("No numeric columns were profiled; the findings summarize categorical counts.")
    lines.append(" ".join(pieces))
    return lines


def _build_data_and_method(
    info: dict[str, Any], path: Path, request: str
) -> list[str]:
    lines = ["## Data and method", ""]
    rows = info.get("rows")
    columns = info.get("columns") or []
    source = display_path(path)
    if rows is not None:
        text = f"The report profiles `{source}` with {rows:,} rows"
        if columns:
            text += f" and {len(columns)} columns ({', '.join(columns)})"
        text += "."
    else:
        text = f"The report profiles `{source}`."
    text += (
        " Numeric totals, means, ranges, and grouped sums were computed directly "
        "from the file by the deterministic profiler; they are not estimates from "
        "the preview."
    )
    if info.get("truncated"):
        text += (
            " The profile is truncated to the first 5,000 rows, so the figures "
            "describe that profiled subset."
        )
    clean_request = " ".join((request or "").split())[:300].rstrip()
    if clean_request.endswith("."):
        clean_request = clean_request[:-1].rstrip()
    if clean_request:
        text += f" The request was: “{clean_request}”."
    lines.append(text)
    return lines


def _build_key_findings(info: dict[str, Any]) -> list[str]:
    lines = ["## Key findings", ""]
    numeric = info.get("numeric") or []
    categorical = info.get("categorical") or []
    grouped = info.get("grouped") or []
    numeric_by_name = {item["name"]: item for item in numeric}
    if not numeric and not categorical:
        lines.append("- No numeric or categorical columns were available in the profile.")
        return lines
    for item in numeric:
        details: list[str] = []
        if item.get("sum") is not None:
            details.append(f"total {_format_number(item['sum'])}")
        if item.get("mean") is not None:
            details.append(f"mean {_format_number(item['mean'])}")
        if item.get("min") is not None and item.get("max") is not None:
            details.append(
                f"range {_format_number(item['min'])} to {_format_number(item['max'])}"
            )
        if item.get("missing") is not None and item["missing"] > 0:
            details.append(f"{int(item['missing']):,} missing")
        lines.append(
            f"- {_display_name(item['name'])}: "
            + "; ".join(details)
            + f"; {int(item['count']):,} non-missing row(s)."
        )
    for item in categorical:
        counts = "; ".join(
            f"{name} ({count:,})" for name, count in item.get("counts", {}).items()
        )
        text = (
            f"- {_display_name(item['name'])}: {int(item['distinct']):,} "
            "distinct value(s)"
        )
        if counts:
            text += f"; most frequent: {counts}"
        if item.get("missing") is not None and item["missing"] > 0:
            text += f"; {int(item['missing']):,} missing"
        lines.append(text + ".")
    for item in grouped:
        total = (numeric_by_name.get(item["metric"]) or {}).get("sum")
        parts: list[str] = []
        for name, value in item["values"]:
            text = f"{name} {_format_number(value)}"
            if total:
                text += f" ({value / total * 100:.1f}% of total)"
            parts.append(text)
        if parts:
            lines.append(
                f"- {_display_name(item['metric'])} by {item['dimension']}: "
                + "; ".join(parts)
                + "."
            )
    return lines


def _build_trends(info: dict[str, Any]) -> list[str]:
    lines = ["## Trends and comparisons", ""]
    grouped = info.get("grouped") or []
    for item in grouped:
        sentence = _describe_group_extremes(
            item["values"], item["metric"], item["dimension"]
        )
        if sentence:
            lines.append(f"- {sentence}")
    for sentence in _cross_metric_comparisons(grouped):
        lines.append(f"- {sentence}")
    if not grouped:
        lines.append(
            "- No categorical grouping was available, so no highest/lowest claims are made."
        )
    return lines


def _build_data_quality(info: dict[str, Any]) -> list[str]:
    lines = ["## Data quality and caveats", ""]
    rows = info.get("rows")
    if rows is not None:
        text = f"- Rows profiled: {rows:,}."
        if info.get("truncated"):
            text += " The profile is truncated to the first 5,000 rows."
        lines.append(text)
    missing_known: list[str] = []
    missing_parts: list[str] = []
    for item in (info.get("numeric") or []) + (info.get("categorical") or []):
        if item.get("missing") is None:
            continue
        missing_known.append(str(item["name"]))
        if item["missing"] > 0:
            missing_parts.append(f"{item['name']} ({int(item['missing']):,})")
    if missing_parts:
        lines.append("- Missing values were found in: " + ", ".join(missing_parts) + ".")
    elif missing_known:
        lines.append("- No missing values were found in the profiled columns.")
    else:
        lines.append("- The profile did not include missing-value counts.")
    if rows is not None and rows < 30:
        lines.append(
            f"- The profiled dataset is small ({rows:,} rows); comparisons are "
            "descriptive and may not generalize."
        )
    lines.append("- The report describes the profiled data; it does not establish causation.")
    return lines


def _build_recommendations(info: dict[str, Any]) -> list[str]:
    lines = ["## Recommendations", ""]
    grouped = info.get("grouped") or []
    for dimension, items in _grouped_by_dimension(grouped).items():
        highest: dict[str, list[str]] = {}
        lowest: dict[str, list[str]] = {}
        for item in items:
            extremes = _group_extremes(item["values"])
            if not extremes:
                continue
            highs, high, lows, low = extremes
            if abs(high - low) < 1e-9:
                continue
            if len(highs) == 1:
                highest.setdefault(highs[0], []).append(str(item["metric"]))
            if len(lows) == 1:
                lowest.setdefault(lows[0], []).append(str(item["metric"]))
        for name, metrics in highest.items():
            lines.append(
                f"- Focus attention on {name} in {dimension}: it has "
                f"the highest {_join_names(metrics)}."
            )
        for name, metrics in lowest.items():
            lines.append(
                f"- Investigate {name} in {dimension}: it has the "
                f"lowest {_join_names(metrics)}."
            )
    if len(lines) == 2:
        lines.append(
            "- No grouped comparisons were available; add a categorical dimension "
            "to support prioritisation."
        )
    rows = info.get("rows")
    if rows is not None and rows < 30:
        lines.append(
            "- Validate these findings with a larger sample before making major commitments."
        )
    else:
        lines.append(
            "- Validate the comparisons against business context before making major commitments."
        )
    return lines


def build_data_report(
    profile: str,
    path: Path,
    *,
    request: str = "",
    title: str | None = None,
) -> str:
    """Build a deterministic, source-backed report from a profiler result."""
    info = _parse_data_profile(profile)
    if not info.get("numeric") and not info.get("categorical"):
        return ""
    clean_title = " ".join((title or _default_data_title(path)).split())
    clean_title = clean_title.lstrip("#").strip() or _default_data_title(path)
    sections = [
        f"# {clean_title}",
        "\n".join(_build_executive_summary(info)),
        "\n".join(_build_data_and_method(info, path, request)),
        "\n".join(_build_key_findings(info)),
        "\n".join(_build_trends(info)),
        "\n".join(_build_data_quality(info)),
        "\n".join(_build_recommendations(info)),
    ]
    appendix = build_calculation_appendix(profile)
    if appendix:
        sections.append(appendix.rstrip())
    return clean_document_text("\n\n".join(sections))


def build_data_report_messages(
    path: Path,
    request: str,
    data_text: str,
    profile: str,
    history: list[dict] | None = None,
) -> list[dict]:
    now = datetime.now()
    system = (
        "You are a senior data analyst. You write decision-useful reports from "
        "local data, with exact figures and clear caveats. You never invent rows "
        f"or statistics. Today is {now.strftime('%A, %d %B %Y')}.\n"
        "Output only the finished report in Markdown. Do not include a preamble."
    )
    user = (
        f"Data file: {path}\n"
        f"User request: {request}\n\n"
        "Deterministic profile (use these exact figures):\n"
        f"{profile or '(no structured profile available)'}\n\n"
        "Data preview:\n"
        f"{data_text}\n\n"
        "Write a complete report with this structure:\n"
        "# <specific title>\n"
        "## Executive summary\n"
        "## Data and method\n"
        "## Key findings (with exact numbers)\n"
        "## Trends and comparisons\n"
        "## Data quality and caveats\n"
        "## Recommendations\n"
        "\n"
        "Rules:\n"
        "- Use only numbers from the profile or preview; never invent data.\n"
        "- Show the calculation or comparison behind each key finding.\n"
        "- Call out missing values and small samples, but do not claim the data was "
        "rounded or truncated unless the profile says '(truncated)'.\n"
        "- Separate observed facts from interpretation.\n"
        "- Do not write an appendix; a deterministic calculations appendix is added "
        "after your report.\n"
        "- Aim for 800 to 1,600 words; do not pad."
    )
    messages = [{"role": "system", "content": system}]
    messages.extend(_history_for_prompt(history))
    messages.append({"role": "user", "content": user})
    return messages


def with_source_links(content: str, sources: list[dict]) -> str:
    """Append concrete URLs for any sources the model omitted."""
    missing = [
        (index, source)
        for index, source in enumerate(sources, 1)
        if source.get("url") and source["url"] not in content
    ]
    if not missing:
        return content
    links = ["", "## Source links", ""]
    for index, source in missing:
        title = source.get("title") or source.get("url") or "Source"
        links.append(f"{index}. [{title}]({source['url']})")
    return content.rstrip() + "\n" + "\n".join(links) + "\n"


@dataclass
class ResearchResult:
    topic: str
    plan: DocumentPlan
    content: str
    final_path: Path
    exported: Path | None
    export_error: str
    sources: list[dict] = field(default_factory=list)
    summary: str = ""

    @property
    def display_path(self) -> str:
        return display_path(self.final_path)


class ResearchService:
    """Search → read → synthesize → export research pipeline."""

    def __init__(self, hub: Any, agent: Any) -> None:
        self.hub = hub
        self.agent = agent

    async def _notify_job(
        self,
        *,
        job_id: str | None,
        title: str | None = None,
        detail: str | None = None,
    ) -> None:
        job = overlay.job_snapshot() or {}
        target = job_id or str(job.get("id") or "")
        if target and job.get("id") == target:
            fields: dict[str, Any] = {}
            if title is not None:
                fields["title"] = title
            if detail is not None:
                fields["detail"] = detail
            if fields:
                overlay.update_job(job_id=target, **fields)
                job = overlay.job_snapshot() or job
                await self.hub.broadcast({"type": "job", "job": job})
                await self.hub.broadcast(
                    {
                        "type": "task",
                        "text": str(job.get("title") or ""),
                        "kind": str(job.get("kind") or "research"),
                        "status": str(job.get("status") or "running"),
                        "detail": str(job.get("detail") or ""),
                    }
                )

    async def run(
        self,
        topic: str,
        *,
        fmt: str = "docx",
        path: str | None = None,
        max_sources: int = 5,
        history: list[dict] | None = None,
        job_id: str | None = None,
        title: str | None = None,
    ) -> ResearchResult:
        topic = " ".join((topic or "").split()).strip()
        if not topic:
            raise ValueError("research topic is required")
        report_title = (title or f"Research report: {topic}").strip()[:120]
        plan = plan_named_document(report_title, fmt=fmt, path=path)
        if plan.note:
            await self.hub.broadcast({"type": "info", "message": plan.note})
        await self.hub.broadcast(plan.start_payload())
        await self._notify_job(
            job_id=job_id,
            title=f"Researching {topic[:70]}",
            detail="Building a search plan",
        )

        async def progress(message: str) -> None:
            await self._notify_job(job_id=job_id, detail=message[:180])

        try:
            sources = await gather_sources(topic, max_sources=max_sources, on_progress=progress)
            if not sources:
                await self.hub.broadcast(
                    {
                        "type": "info",
                        "message": (
                            "I couldn't fetch usable web sources. I'll write the report from "
                            "general knowledge and mark the limitation."
                        ),
                    }
                )
            await self._notify_job(
                job_id=job_id,
                title=f"Writing research report: {topic[:60]}",
                detail=f"Synthesising {len(sources)} sources",
            )
            provider = get_provider(self.agent.provider_name)
            messages = build_research_messages(topic, sources, history=history)
            content = ""
            async for chunk in provider.stream_chat(
                model=self.agent.model,
                messages=messages,
                tools=None,
                temperature=0.35,
                max_tokens=int(config.llm.get("document_max_output_tokens", 4096)),
            ):
                if not chunk.text:
                    continue
                content += chunk.text
                await self.hub.broadcast(
                    {"type": "document_token", "id": plan.id, "text": chunk.text}
                )
            content = clean_document_text(content)
            if not content.strip():
                raise RuntimeError("The model returned an empty research report.")
            # Local models often drop URLs from their References section. Add
            # concrete links for anything missing so the report is auditable.
            content = with_source_links(content, sources)
            await self._notify_job(job_id=job_id, detail="Saving and exporting the report")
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
            return ResearchResult(
                topic=topic,
                plan=plan,
                content=content,
                final_path=final,
                exported=exported,
                export_error=error,
                sources=sources,
                summary=spoken_summary(content, topic),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.hub.broadcast(
                {"type": "document_error", "id": plan.id, "message": str(exc)}
            )
            raise

    async def run_local_data(
        self,
        path: Path,
        request: str,
        *,
        fmt: str = "docx",
        history: list[dict] | None = None,
        job_id: str | None = None,
        title: str | None = None,
    ) -> ResearchResult:
        """Read a local data file and write a report from its real values."""
        from .tools import tool_read_data

        path = Path(path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Data file not found: {path}")
        if not path.is_file():
            raise IsADirectoryError(f"Expected a file, got: {path}")

        data_text = await tool_read_data({"path": str(path), "limit": 80})
        profile = profile_local_data(path)
        report_title = title or _default_data_title(path)
        output_stem = f"{path.stem}-analysis"
        output_path = str(path.with_name(output_stem))
        plan = plan_named_document(report_title, fmt=fmt, path=output_path)
        if plan.note:
            await self.hub.broadcast({"type": "info", "message": plan.note})
        await self.hub.broadcast(plan.start_payload())
        try:
            await self._notify_job(
                job_id=job_id,
                title=f"Analysing {path.name}"[:80],
                detail=f"Writing {plan.format.upper()} report",
            )
            content = build_data_report(
                profile, path, request=request, title=report_title
            )
            if content:
                # Structured files are summarized deterministically; the model
                # must not be trusted to re-add or re-compare profiled figures.
                for start in range(0, len(content), 180):
                    await self.hub.broadcast(
                        {
                            "type": "document_token",
                            "id": plan.id,
                            "text": content[start : start + 180],
                        }
                    )
                    await asyncio.sleep(0)
            else:
                provider = get_provider(self.agent.provider_name)
                messages = build_data_report_messages(
                    path, request, data_text, profile, history=history
                )
                content = ""
                async for chunk in provider.stream_chat(
                    model=self.agent.model,
                    messages=messages,
                    tools=None,
                    temperature=0.25,
                    max_tokens=int(config.llm.get("document_max_output_tokens", 4096)),
                ):
                    if not chunk.text:
                        continue
                    content += chunk.text
                    await self.hub.broadcast(
                        {"type": "document_token", "id": plan.id, "text": chunk.text}
                    )
                content = clean_document_text(content)
                if not content.strip():
                    raise RuntimeError("The model returned an empty data report.")
                content = replace_data_appendix(content, profile)
            await self._notify_job(job_id=job_id, detail="Saving and exporting the report")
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
            return ResearchResult(
                topic=path.stem,
                plan=plan,
                content=content,
                final_path=final,
                exported=exported,
                export_error=error,
                sources=[],
                summary=spoken_summary(content, path.stem),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.hub.broadcast(
                {"type": "document_error", "id": plan.id, "message": str(exc)}
            )
            raise


_SERVICE: ResearchService | None = None


def set_research_service(service: ResearchService | None) -> None:
    global _SERVICE
    _SERVICE = service


def get_research_service() -> ResearchService | None:
    return _SERVICE
