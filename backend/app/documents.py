from __future__ import annotations

import html
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .access import access, display_path

HOME = Path.home()
DOCS_DIR = HOME / "Documents" / "Jarvis"
SUPPORTED_FORMATS = {"md", "txt", "html", "docx", "pdf", "odt", "rtf"}
BINARY_FORMATS = {"docx", "pdf", "odt", "rtf"}

_VERB = r"(?:write|create|draft|compose|make|prepare|generate|produce|type\s+up)"
_NOUN = (
    r"(?:document|report|essay|letter|article|story|resume|cv|proposal|plan|"
    r"summary|notes|memo|thesis|blog\s*post|speech|docx|pdf|markdown|"
    r"text\s*file|word\s*document)"
)
_DOC_REQUEST = re.compile(rf"(?is)\b{_VERB}\b.{{0,100}}?\b{_NOUN}\b")
_VERB_ONLY = re.compile(rf"(?is)\b{_VERB}\b")
_FILE_EXT = re.compile(r"(?i)\.(?:md|txt|html?|docx|pdf|odt|rtf)\b")
_FORMAT_PATTERNS = (
    ("pdf", re.compile(r"\bpdf\b", re.I)),
    (
        "docx",
        re.compile(
            r"\b(docx|word\s*(?:document|format)|ms\s*word|microsoft\s*word)\b", re.I
        ),
    ),
    ("odt", re.compile(r"\bodt\b", re.I)),
    ("rtf", re.compile(r"\brtf\b", re.I)),
    ("html", re.compile(r"\bhtml?\b", re.I)),
    (
        "txt",
        re.compile(r"\b(text\s*(?:file|format|document)|plain\s*text|txt)\b", re.I),
    ),
    ("md", re.compile(r"\b(markdown|md)\b", re.I)),
)
_PATH_TOKEN = re.compile(
    r"(?i)(~?/[\w .@%+,\-()\[\]]+?\.(?:md|txt|html?|docx|pdf|odt|rtf)"
    r"|[\w][\w .@%+,\-()\[\]]*?\.(?:md|txt|html?|docx|pdf|odt|rtf))"
)
_ABOUT = re.compile(
    r"(?i)\b(?:about|on|regarding|covering|titled|called|named)\s+(.+)", re.S
)
_TRAILING_FORMAT = re.compile(
    r"(?i)\s+(?:in|as|using|to)\s+(?:a\s+|an\s+|the\s+)?"
    r"(?:markdown|md|text|txt|html|pdf|docx|word|odt|rtf)\b.*$"
)
_LEADING_REQUEST = re.compile(
    rf"(?is)^\s*(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)?"
    rf"{_VERB}\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?"
    rf"(?:{_NOUN})?\s*(?:about|on|regarding|covering|titled)?\s*"
)


def is_document_request(text: str) -> bool:
    """True for requests that should stream into the live document editor."""
    text = (text or "").strip()
    if not text:
        return False
    if _DOC_REQUEST.search(text):
        return True
    # "write report.pdf", "create notes.md" etc.
    return bool(_VERB_ONLY.search(text) and _FILE_EXT.search(text))


def detect_format(text: str, suffix: str | None = None) -> str:
    if suffix:
        value = suffix.lstrip(".").lower()
        if value in SUPPORTED_FORMATS:
            return value
    for name, pattern in _FORMAT_PATTERNS:
        if pattern.search(text):
            return name
    # A generic "document/report/letter" is most useful as a Word file; notes
    # stay Markdown because they are meant to be edited as text.
    if re.search(r"(?i)\b(notes|outline|summary|markdown)\b", text):
        return "md"
    return "docx"


def _extract_path(text: str) -> str:
    quoted = [
        q.strip()
        for q in re.findall(r"[\"'`]([^\"'`\n]+)[\"'`]", text)
        if q.strip().lower().endswith(tuple("." + fmt for fmt in SUPPORTED_FORMATS))
    ]
    candidates = quoted + [m.group(0).strip() for m in _PATH_TOKEN.finditer(text)]
    for raw in candidates:
        if raw.lower().endswith(tuple("." + fmt for fmt in SUPPORTED_FORMATS)):
            return raw
    return ""


def extract_path(text: str) -> str:
    """Public wrapper used by research/tool flows."""
    return _extract_path(text)


def normalize_format(value: str | None, suffix: str | None = None) -> str:
    """Map friendly format names to the formats documents.py can export."""
    raw = (value or "").strip().lower().lstrip(".")
    aliases = {
        "word": "docx",
        "word document": "docx",
        "microsoft word": "docx",
        "markdown": "md",
        "text": "txt",
        "plain text": "txt",
        "htm": "html",
    }
    raw = aliases.get(raw, raw)
    if raw in SUPPORTED_FORMATS:
        return raw
    if suffix:
        suffix_value = suffix.lstrip(".").lower()
        suffix_value = aliases.get(suffix_value, suffix_value)
        if suffix_value in SUPPORTED_FORMATS:
            return suffix_value
    return "docx"


def _title(text: str, fmt: str) -> str:
    text = _TRAILING_FORMAT.sub("", text, count=1)
    letter = re.search(
        r"(?i)\b(letter|email|memo)\s+(to|for)\s+(.+)", text, re.S
    )
    if letter:
        raw = f"{letter.group(1).title()} {letter.group(2)} {letter.group(3)}"
    else:
        match = _ABOUT.search(text)
        raw = match.group(1) if match else text
        raw = _LEADING_REQUEST.sub("", raw)
    raw = raw.strip(" .!?\"'`\n\t")
    if not raw:
        raw = {
            "docx": "Document",
            "pdf": "Document",
            "txt": "Notes",
            "md": "Notes",
        }.get(fmt, "Document")
    if raw[:1].islower():
        raw = raw[:1].upper() + raw[1:]
    return raw[:120]


def _slug(text: str) -> str:
    value = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
    value = re.sub(r"[-\s]+", "-", value).strip("-")
    return value[:64] or "document"


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 100):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem}-{uuid.uuid4().hex[:6]}{path.suffix}")


def _unique_pair(final: Path, source: Path) -> tuple[Path, Path]:
    """Keep the export source and final document on the same stem."""
    if source == final:
        final = _unique(final)
        return final, final
    if not final.exists() and not source.exists():
        return final, source
    for index in range(2, 100):
        candidate = final.with_name(f"{final.stem}-{index}{final.suffix}")
        candidate_source = candidate.with_suffix(source.suffix)
        if not candidate.exists() and not candidate_source.exists():
            return candidate, candidate_source
    return _unique(final), _unique(source)


def _inside_docs(path: Path) -> Path:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    return DOCS_DIR / path.name


@dataclass
class DocumentPlan:
    id: str
    title: str
    format: str
    source_path: Path
    final_path: Path
    note: str = ""

    def start_payload(self) -> dict:
        return {
            "type": "document_start",
            "id": self.id,
            "path": str(self.source_path),
            "display": display_path(self.source_path),
            "title": self.title,
            "format": self.format,
            "final_path": str(self.final_path),
            "final_display": display_path(self.final_path),
            "note": self.note,
        }


def plan_document(user_text: str) -> DocumentPlan:
    text = " ".join((user_text or "").split())
    explicit = _extract_path(text)
    suffix = Path(explicit).suffix if explicit else ""
    fmt = detect_format(text, suffix)
    title = _title(text, fmt)

    if explicit:
        raw = Path(explicit).expanduser()
        if not raw.is_absolute():
            active = access.active_project()
            base = Path(active) if active else DOCS_DIR
            raw = base / raw
        final = raw.resolve()
        if not final.suffix:
            final = final.with_suffix("." + fmt)
    else:
        active = access.active_project()
        base = Path(active) if active else DOCS_DIR
        final = base / f"{_slug(title)}.{fmt}"

    if fmt in {"md", "txt"}:
        source = final
    else:
        source = final.with_suffix(".md")
    final, source = _unique_pair(final, source)

    note = ""
    try:
        if not access.is_allowed(source, write=True):
            note = (
                f"{display_path(source)} is outside the allowed folders, so I saved "
                f"the document in {display_path(DOCS_DIR)} instead."
            )
            final = _inside_docs(final)
            source = final if fmt in {"md", "txt"} else final.with_suffix(".md")
            final, source = _unique_pair(final, source)
    except Exception as exc:
        note = f"I fell back to {display_path(DOCS_DIR)}: {exc}"
        final = _inside_docs(final)
        source = final if fmt in {"md", "txt"} else final.with_suffix(".md")
        final, source = _unique_pair(final, source)

    source.parent.mkdir(parents=True, exist_ok=True)
    final.parent.mkdir(parents=True, exist_ok=True)
    return DocumentPlan(
        id=uuid.uuid4().hex[:10],
        title=title,
        format=fmt,
        source_path=source,
        final_path=final,
        note=note,
    )


def plan_named_document(
    title: str,
    fmt: str = "docx",
    path: str | None = None,
) -> DocumentPlan:
    """Create a document plan from a title and an explicit format.

    This is used by research reports and tool-driven document creation where
    there is no natural-language prompt to parse. Access rules are identical to
    the normal document flow: an explicit path is used only when it is allowed,
    otherwise the document falls back to ``~/Documents/Jarvis``.
    """
    title = " ".join(str(title or "").split())[:120] or "Document"
    explicit = str(path or "").strip()
    suffix = Path(explicit).suffix if explicit else ""
    fmt = normalize_format(fmt, suffix)

    if explicit:
        raw = Path(explicit).expanduser()
        if not raw.is_absolute():
            active = access.active_project()
            base = Path(active) if active else DOCS_DIR
            raw = base / raw
        final = raw.resolve()
        if not final.suffix:
            final = final.with_suffix("." + fmt)
        elif final.suffix.lstrip(".").lower() in SUPPORTED_FORMATS:
            fmt = final.suffix.lstrip(".").lower()
        else:
            # Never export a DOCX/PDF over an unrelated extension such as .csv.
            final = final.with_suffix("." + fmt)
    else:
        active = access.active_project()
        base = Path(active) if active else DOCS_DIR
        final = base / f"{_slug(title)}.{fmt}"

    if fmt in {"md", "txt"}:
        source = final
    else:
        source = final.with_suffix(".md")
    final, source = _unique_pair(final, source)

    note = ""
    try:
        if not access.is_allowed(source, write=True):
            note = (
                f"{display_path(source)} is outside the allowed folders, so I saved "
                f"the document in {display_path(DOCS_DIR)} instead."
            )
            final = _inside_docs(final)
            source = final if fmt in {"md", "txt"} else final.with_suffix(".md")
            final, source = _unique_pair(final, source)
    except Exception as exc:
        note = f"I fell back to {display_path(DOCS_DIR)}: {exc}"
        final = _inside_docs(final)
        source = final if fmt in {"md", "txt"} else final.with_suffix(".md")
        final, source = _unique_pair(final, source)

    source.parent.mkdir(parents=True, exist_ok=True)
    final.parent.mkdir(parents=True, exist_ok=True)
    return DocumentPlan(
        id=uuid.uuid4().hex[:10],
        title=title,
        format=fmt,
        source_path=source,
        final_path=final,
        note=note,
    )


def document_system_prompt(plan: DocumentPlan) -> str:
    if plan.format == "txt":
        style = "Write plain text only. Do not use Markdown headings, asterisks, or code fences."
    else:
        style = (
            "Write the document body in Markdown. Start with one level-1 heading. "
            "Use headings, short paragraphs, and lists where they help. "
            "Do not use code fences."
        )
    return (
        "You are Jarvis writing a complete document for the user. "
        "Output only the document content: no preamble, no explanation, no closing remarks, "
        "and never say 'here is the document'.\n"
        f"Title: {plan.title}\n"
        f"Requested format: {plan.format}\n"
        f"{style}\n"
        "Write in the same language as the user's request. If they speak Tamil, write the "
        "document in Tamil; otherwise write English.\n"
        "Make it genuinely useful and complete. Aim for roughly 600 to 1200 words "
        "unless the request clearly asks for something shorter or longer. "
        "Do not call tools while writing."
    )


def clean_document_text(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"(?s)^```[^\n]*\n?", "", value)
        value = re.sub(r"(?s)\n?```\s*$", "", value)
    return value.strip() + ("\n" if value.strip() else "")


def _inline_html(text: str) -> str:
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', text)
    return text


def markdown_to_html(markdown: str) -> str:
    """A small, dependency-free Markdown subset for DOCX/PDF export."""
    markdown = markdown.replace("\r\n", "\n")
    # Models often use the bold/setext form (**Title** followed by =====) instead
    # of an ATX heading. Normalise it so Word/PDF exports get real headings.
    markdown = re.sub(
        r"(?m)^[ \t]*\*\*(.+?)\*\*[ \t]*\n=+[ \t]*$", r"# \1", markdown
    )
    markdown = re.sub(
        r"(?m)^[ \t]*\*\*(.+?)\*\*[ \t]*\n-{3,}[ \t]*$", r"## \1", markdown
    )
    markdown = re.sub(
        r"(?m)^[ \t]*([^\n#*`>+-][^\n]*?)[ \t]*\n=+[ \t]*$", r"# \1", markdown
    )
    markdown = re.sub(
        r"(?m)^[ \t]*([^\n#*`>+-][^\n]*?)[ \t]*\n-{3,}[ \t]*$", r"## \1", markdown
    )
    lines = markdown.split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    list_kind = ""
    in_code = False
    code: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_inline_html(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal list_kind
        if list_kind:
            out.append(f"</{list_kind}>")
            list_kind = ""

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                out.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
                code.clear()
                in_code = False
            else:
                flush_paragraph()
                close_list()
                in_code = True
            continue
        if in_code:
            code.append(line)
            continue
        if not stripped:
            flush_paragraph()
            close_list()
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_paragraph()
            close_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline_html(heading.group(2))}</h{level}>")
            continue
        if re.match(r"^---+$", stripped):
            flush_paragraph()
            close_list()
            out.append("<hr/>")
            continue
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        ordered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if bullet or ordered:
            flush_paragraph()
            wanted = "ul" if bullet else "ol"
            if list_kind != wanted:
                close_list()
                list_kind = wanted
                out.append(f"<{wanted}>")
            out.append(f"<li>{_inline_html((bullet or ordered).group(1))}</li>")
            continue
        quote = re.match(r"^>\s?(.*)$", stripped)
        if quote:
            flush_paragraph()
            close_list()
            out.append(f"<blockquote>{_inline_html(quote.group(1))}</blockquote>")
            continue
        paragraph.append(stripped)

    flush_paragraph()
    close_list()
    if in_code and code:
        out.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
    body = "\n".join(out)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<style>"
        "body{font-family:Calibri,Arial,sans-serif;font-size:11pt;line-height:1.5;"
        "margin:2.2cm 2.4cm;color:#111}"
        "h1{font-size:22pt;margin:0 0 14pt}h2{font-size:15pt;margin:18pt 0 8pt}"
        "h3{font-size:12.5pt;margin:14pt 0 6pt}p{margin:0 0 9pt}"
        "li{margin:0 0 4pt}blockquote{margin:10pt 0;padding:6pt 12pt;"
        "border-left:3pt solid #bbb;color:#444}"
        "code{font-family:monospace;background:#f2f2f2;padding:1pt 3pt}"
        "</style></head><body>"
        f"{body}</body></html>"
    )


async def save_document(plan: DocumentPlan, content: str) -> tuple[Path | None, str]:
    """Save the live editor content, export the requested format, notify the UI."""
    from .tools import _unified_diff

    source = plan.source_path
    existed = source.exists()
    before = ""
    if existed:
        try:
            before = source.read_text(errors="replace")
        except OSError:
            before = ""
    source.parent.mkdir(parents=True, exist_ok=True)
    access.record_undo(source, existed, before)
    source.write_text(content, encoding="utf-8")
    diff = _unified_diff(source, before, content)
    await access.file_event(
        "write", source, f"{len(content)} characters (live document)", diff=diff
    )
    exported, error = export_document(plan, content)
    if exported is not None and exported != source:
        await access.file_event("write", exported, f"exported from {source.name}")
    return exported, error


def export_document(plan: DocumentPlan, content: str) -> tuple[Path | None, str]:
    """Write/export the requested format. Returns (path, error)."""
    fmt = plan.format
    source = plan.source_path
    final = plan.final_path
    if fmt in {"md", "txt"}:
        return source, ""
    if fmt == "html":
        final.write_text(markdown_to_html(content), encoding="utf-8")
        return final, ""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None, "LibreOffice is not installed, so I kept the Markdown source."
    filters = {
        "docx": "docx:MS Word 2007 XML",
        "odt": "odt",
        "rtf": "rtf:Rich Text Format",
        "pdf": "pdf",
    }
    convert_to = filters.get(fmt, fmt)
    try:
        # Convert in a private directory so LibreOffice's output name matches
        # the final stem and an existing .html file is never overwritten.
        with tempfile.TemporaryDirectory(prefix="jarvis-doc-", dir="/tmp") as tmpdir:
            temp = Path(tmpdir) / f"{final.stem}.html"
            temp.write_text(markdown_to_html(content), encoding="utf-8")
            proc = subprocess.run(
                [
                    soffice,
                    "--headless",
                    "-env:UserInstallation=file:///tmp/jarvis-libreoffice",
                    "--convert-to",
                    convert_to,
                    "--outdir",
                    tmpdir,
                    str(temp),
                ],
                capture_output=True,
                text=True,
                timeout=90,
            )
            produced = Path(tmpdir) / f"{final.stem}.{fmt}"
            if produced.exists() and produced.is_file():
                shutil.move(str(produced), str(final))
                return final, ""
            detail = (proc.stderr or proc.stdout or "").strip()
            return None, f"LibreOffice export failed{(': ' + detail[-300:]) if detail else '.'}"
    except Exception as exc:
        return None, f"LibreOffice export failed: {exc}"
