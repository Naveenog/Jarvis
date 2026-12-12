import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  ChevronUp,
  FileText,
  Folder,
  FolderOpen,
  Home,
  Loader2,
  Maximize2,
  Minimize2,
  RotateCcw,
  Save,
  X,
} from "lucide-react";
import { clsx } from "clsx";
import type { DocumentSession } from "../types";

type Entry = {
  name: string;
  path: string;
  display: string;
  is_dir: boolean;
  size: number | null;
  modified: number | null;
};

type ListResponse = {
  ok: boolean;
  path?: string;
  display?: string;
  parent?: string | null;
  active_project?: string | null;
  writable?: boolean;
  entries?: Entry[];
  truncated?: boolean;
  error?: string;
};

type FileResponse = {
  ok: boolean;
  path?: string;
  display?: string;
  content?: string;
  size?: number;
  modified?: number;
  binary?: boolean;
  writable?: boolean;
  error?: string;
};

async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  let data: Record<string, unknown> = {};
  try {
    data = (await res.json()) as Record<string, unknown>;
  } catch {
    /* ignore */
  }
  if (!res.ok || data.ok === false) {
    throw new Error(String(data.error ?? `Request failed (${res.status})`));
  }
  return data as T;
}

function formatSize(size: number | null): string {
  if (size === null || size === undefined) return "";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export function FileBrowser({
  open,
  onClose,
  initialPath,
  activeProject,
  liveDocument,
}: {
  open: boolean;
  onClose: () => void;
  initialPath?: string | null;
  activeProject: string | null;
  liveDocument?: DocumentSession | null;
}) {
  const [dir, setDir] = useState<string | null>(null);
  const [display, setDisplay] = useState("");
  const [parent, setParent] = useState<string | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedDisplay, setSelectedDisplay] = useState("");
  const [content, setContent] = useState("");
  const [original, setOriginal] = useState("");
  const [writable, setWritable] = useState(false);
  const [dirWritable, setDirWritable] = useState(false);
  const [binary, setBinary] = useState(false);
  const [loadingDir, setLoadingDir] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [diff, setDiff] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [box, setBox] = useState<{ x: number; y: number; w: number; h: number } | null>(null);
  const editorRef = useRef<HTMLTextAreaElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const resizeStart = useRef<{ x: number; y: number; w: number; h: number } | null>(null);

  const dirty = selected !== null && content !== original;
  const liveStreaming = Boolean(liveDocument?.streaming);

  const loadFile = useCallback(async (path: string) => {
    setLoadingFile(true);
    setError(null);
    try {
      const data = await api<FileResponse>(`/api/file?path=${encodeURIComponent(path)}`);
      setSelected(data.path ?? path);
      setSelectedDisplay(data.display ?? path);
      setContent(data.content ?? "");
      setOriginal(data.content ?? "");
      setBinary(Boolean(data.binary));
      setWritable(Boolean(data.writable));
      setDiff(null);
      setNotice(null);
    } catch (exc) {
      setError((exc as Error).message);
    } finally {
      setLoadingFile(false);
    }
  }, []);

  const openDir = useCallback(
    async (path?: string | null) => {
      setLoadingDir(true);
      setError(null);
      try {
        const query = path ? `?path=${encodeURIComponent(path)}` : "";
        const data = await api<ListResponse>(`/api/files${query}`);
        setDir(data.path ?? null);
        setDisplay(data.display ?? data.path ?? "");
        setParent(data.parent ?? null);
        setEntries(data.entries ?? []);
        setTruncated(Boolean(data.truncated));
        setDirWritable(Boolean(data.writable));
      } catch (exc) {
        // The requested path may be a file: open its parent, then load it.
        if (path) {
          const parentPath = path.replace(/\/[^/]+\/?$/, "") || "/";
          try {
            const data = await api<ListResponse>(
              `/api/files?path=${encodeURIComponent(parentPath)}`,
            );
            setDir(data.path ?? null);
            setDisplay(data.display ?? data.path ?? "");
            setParent(data.parent ?? null);
            setEntries(data.entries ?? []);
            setTruncated(Boolean(data.truncated));
            setDirWritable(Boolean(data.writable));
            await loadFile(path);
            return;
          } catch {
            /* fall through to the original error */
          }
        }
        setError((exc as Error).message);
      } finally {
        setLoadingDir(false);
      }
    },
    [loadFile],
  );

  const close = useCallback(() => {
    if (dirty && !liveStreaming && !window.confirm("Discard unsaved changes?")) return;
    onClose();
  }, [dirty, liveStreaming, onClose]);

  useEffect(() => {
    if (!open) return;
    setSelected(null);
    setSelectedDisplay("");
    setContent("");
    setOriginal("");
    setDiff(null);
    setError(null);
    setNotice(null);
    setExpanded(false);
    setBox(null);
    const target = liveDocument
      ? liveDocument.path.replace(/\/[^/]+\/?$/, "") || "/"
      : initialPath || null;
    openDir(target);
  }, [open, initialPath, openDir, liveDocument?.id, liveDocument?.path]);

  useEffect(() => {
    if (!open || !liveDocument) return;
    setSelected(liveDocument.path);
    setSelectedDisplay(liveDocument.display || liveDocument.path);
    setContent(liveDocument.content);
    setOriginal(liveDocument.done ? liveDocument.content : "");
    setWritable(true);
    setBinary(false);
    setDiff(null);
    setError(liveDocument.error || null);
    const exported = liveDocument.exported && liveDocument.finalDisplay
      ? `Saved and exported to ${liveDocument.finalDisplay}.`
      : liveDocument.done
        ? "Saved."
        : "Jarvis is writing this document live…";
    setNotice(liveDocument.note || exported);
    if (liveDocument.done && dir) void openDir(dir);
  }, [
    open,
    liveDocument?.id,
    liveDocument?.content,
    liveDocument?.done,
    liveDocument?.streaming,
    liveDocument?.error,
    liveDocument?.note,
    liveDocument?.path,
    liveDocument?.display,
    liveDocument?.exported,
    liveDocument?.finalDisplay,
    dir,
    openDir,
  ]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (expanded || box) {
          setExpanded(false);
          setBox(null);
          return;
        }
        close();
        return;
      }
      const target = event.target as HTMLElement | null;
      const typing =
        !!target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      if (
        !typing &&
        !event.repeat &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.altKey &&
        (event.key === "e" || event.key === "E")
      ) {
        event.preventDefault();
        event.stopPropagation();
        setExpanded((value) => !value);
        setBox(null);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, expanded, box, close]);

  const beginResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    const rect = panelRef.current?.getBoundingClientRect();
    if (!rect) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    resizeStart.current = { x: event.clientX, y: event.clientY, w: rect.width, h: rect.height };
    setBox({ x: rect.left, y: rect.top, w: rect.width, h: rect.height });
    setExpanded(false);
  };

  const doResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    const start = resizeStart.current;
    if (!start) return;
    const maxW = Math.max(520, window.innerWidth - start.x - 8);
    const maxH = Math.max(360, window.innerHeight - start.y - 8);
    setBox((current) =>
      current
        ? {
            ...current,
            w: Math.min(maxW, Math.max(520, start.w + event.clientX - start.x)),
            h: Math.min(maxH, Math.max(360, start.h + event.clientY - start.y)),
          }
        : current,
    );
  };

  const endResize = () => {
    resizeStart.current = null;
  };

  const save = useCallback(async () => {
    if (!selected || saving) return;
    setSaving(true);
    setError(null);
    try {
      const data = await api<{ ok: boolean; diff?: string }>("/api/file", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: selected, content }),
      });
      setOriginal(content);
      setDiff(data.diff ?? null);
      setNotice("Saved.");
    } catch (exc) {
      setError((exc as Error).message);
    } finally {
      setSaving(false);
    }
  }, [selected, saving, content]);

  const undo = useCallback(async () => {
    setError(null);
    try {
      const data = await api<{ ok: boolean; message: string }>("/api/undo", { method: "POST" });
      setNotice(data.message);
      if (selected) await loadFile(selected);
      if (dir) await openDir(dir);
    } catch (exc) {
      setError((exc as Error).message);
    }
  }, [selected, dir, loadFile, openDir]);

  if (!open) return null;

  return (
    <div
      className={clsx(
        "fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-sm",
        expanded ? "p-1" : "p-2 sm:p-5",
      )}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <div
        ref={panelRef}
        style={
          box
            ? {
                position: "fixed",
                left: box.x,
                top: box.y,
                width: box.w,
                height: box.h,
              }
            : undefined
        }
        className={clsx(
          "fade-in relative flex flex-col overflow-hidden rounded-2xl border border-cyan-400/15 bg-[#060c11] shadow-[0_30px_120px_-30px_rgba(34,211,238,0.35)]",
          box
            ? ""
            : expanded
              ? "h-[97vh] w-full max-w-[1700px]"
              : "h-[86vh] w-full max-w-5xl",
        )}
      >
        <div className="flex flex-wrap items-center gap-2 border-b border-cyan-400/10 px-3 py-2">
          <FolderOpen size={14} className="text-cyan-300/80" />
          <span
            className="cursor-default select-none text-[12px] font-medium text-slate-200"
            title="Double-click to expand or restore"
            onDoubleClick={() => {
              setExpanded((value) => !value);
              setBox(null);
            }}
          >
            {liveDocument ? "Live document" : "Files"}
          </span>
          {liveDocument && (
            <span className="shrink-0 rounded-md border border-violet-400/25 bg-violet-400/10 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wide text-violet-200">
              {liveStreaming ? "writing" : liveDocument.done ? "ready" : "draft"} · {liveDocument.format}
            </span>
          )}
          <span className="min-w-0 flex-1 truncate font-mono text-[10.5px] text-slate-500" title={dir ?? ""}>
            {display || "…"}
          </span>

          <button
            type="button"
            onClick={() => {
              setExpanded((value) => !value);
              setBox(null);
            }}
            title={expanded ? "Restore (E)" : "Expand (E)"}
            className="grid h-7 w-7 place-items-center rounded-md border border-slate-700/60 text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-200"
          >
            {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
          <button
            type="button"
            onClick={() => openDir(parent)}
            disabled={!parent}
            title="Parent folder"
            className="grid h-7 w-7 place-items-center rounded-md border border-slate-700/60 text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-200 disabled:opacity-30"
          >
            <ChevronUp size={13} />
          </button>
          <button
            type="button"
            onClick={() => openDir(null)}
            title="Home / active project"
            className="grid h-7 w-7 place-items-center rounded-md border border-slate-700/60 text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-200"
          >
            <Home size={13} />
          </button>
          <button
            type="button"
            onClick={() => activeProject && openDir(activeProject)}
            disabled={!activeProject}
            title="Active project"
            className="grid h-7 w-7 place-items-center rounded-md border border-slate-700/60 text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-200 disabled:opacity-30"
          >
            <Folder size={13} />
          </button>
          <button
            type="button"
            onClick={undo}
            title="Undo last Jarvis file change"
            className="flex items-center gap-1 rounded-md border border-slate-700/60 px-2 py-1 text-[10.5px] text-slate-300 transition hover:border-cyan-400/30 hover:text-cyan-200"
          >
            <RotateCcw size={12} /> Undo
          </button>
          <button
            type="button"
            onClick={close}
            title="Close"
            className="grid h-7 w-7 place-items-center rounded-md border border-slate-700/60 text-slate-400 transition hover:border-rose-400/30 hover:text-rose-200"
          >
            <X size={13} />
          </button>
        </div>

        {(error || notice) && (
          <div
            className={clsx(
              "border-b px-3 py-1.5 text-[10.5px]",
              error
                ? "border-rose-400/20 bg-rose-400/[0.06] text-rose-200"
                : "border-emerald-400/20 bg-emerald-400/[0.05] text-emerald-200",
            )}
          >
            {error || notice}
          </div>
        )}

        <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[280px_minmax(0,1fr)]">
          <div className="flex min-h-0 flex-col border-b border-cyan-400/10 md:border-b-0 md:border-r">
            <div className="thin-scroll min-h-0 flex-1 overflow-y-auto p-1.5">
              {loadingDir ? (
                <div className="grid place-items-center py-8 text-slate-500">
                  <Loader2 size={16} className="animate-spin" />
                </div>
              ) : entries.length === 0 ? (
                <div className="px-2 py-6 text-center text-[10.5px] text-slate-600">
                  Empty folder
                </div>
              ) : (
                entries.map((entry) => {
                  const active = selected === entry.path;
                  return (
                    <button
                      key={entry.path}
                      type="button"
                      onClick={() => (entry.is_dir ? openDir(entry.path) : loadFile(entry.path))}
                      className={clsx(
                        "flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-[11px] transition",
                        active
                          ? "bg-cyan-400/10 text-cyan-100"
                          : "text-slate-300 hover:bg-slate-800/60",
                        entry.is_dir ? "" : "pl-3",
                      )}
                      title={entry.display}
                    >
                      {entry.is_dir ? (
                        <Folder size={12} className="shrink-0 text-cyan-300/70" />
                      ) : (
                        <FileText size={12} className="shrink-0 text-slate-500" />
                      )}
                      <span className="min-w-0 flex-1 truncate">{entry.name}</span>
                      {!entry.is_dir && (
                        <span className="shrink-0 text-[9px] text-slate-600">
                          {formatSize(entry.size)}
                        </span>
                      )}
                    </button>
                  );
                })
              )}
              {truncated && (
                <div className="px-2 py-2 text-[9.5px] text-amber-300/70">
                  Folder is large — showing the first entries.
                </div>
              )}
            </div>
          </div>

          <div className="flex min-h-0 flex-col">
            {selected ? (
              <>
                <div className="flex items-center gap-2 border-b border-cyan-400/10 px-3 py-1.5">
                  <FileText size={12} className="shrink-0 text-slate-500" />
                  <span
                    className="min-w-0 flex-1 truncate font-mono text-[10.5px] text-slate-300"
                    title={selected}
                  >
                    {selectedDisplay}
                  </span>
                  <span className="shrink-0 text-[9px] uppercase tracking-wide text-slate-600">
                    {binary ? "binary" : dirty ? "modified" : "saved"}
                  </span>
                  <button
                    type="button"
                    onClick={save}
                    disabled={!dirty || saving || binary || !writable || liveStreaming}
                    title={
                      liveStreaming
                        ? "Jarvis is still writing"
                        : writable
                          ? "Save file"
                          : "Write access is not granted"
                    }
                    className="flex items-center gap-1 rounded-md border border-cyan-400/25 bg-cyan-400/10 px-2 py-1 text-[10.5px] text-cyan-100 transition hover:bg-cyan-400/20 disabled:opacity-30"
                  >
                    {saving ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />}
                    Save
                  </button>
                </div>

                {liveDocument?.finalDisplay &&
                  liveDocument.finalDisplay !== selectedDisplay && (
                    <div className="border-b border-cyan-400/10 bg-violet-400/[0.03] px-3 py-1 text-[10px] text-slate-500">
                      Export:{" "}
                      <span className="font-mono text-slate-400">
                        {liveDocument.finalDisplay}
                      </span>
                    </div>
                  )}

                {binary ? (
                  <div className="grid flex-1 place-items-center px-4 text-center text-[11px] text-slate-500">
                    Binary file — editing is disabled.
                  </div>
                ) : loadingFile ? (
                  <div className="grid flex-1 place-items-center text-slate-500">
                    <Loader2 size={16} className="animate-spin" />
                  </div>
                ) : (
                  <textarea
                    ref={editorRef}
                    value={content}
                    onChange={(event) => setContent(event.target.value)}
                    readOnly={liveStreaming}
                    spellCheck={false}
                    className={clsx(
                      "thin-scroll min-h-0 flex-1 resize-none bg-[#05090d] px-3 py-2 font-mono text-[11.5px] leading-relaxed outline-none",
                      liveStreaming ? "cursor-default text-violet-100" : "text-slate-200",
                    )}
                  />
                )}

                {diff && (
                  <details className="border-t border-cyan-400/10 bg-black/40">
                    <summary className="cursor-pointer px-3 py-1.5 text-[10px] uppercase tracking-wide text-slate-500 hover:text-slate-300">
                      Last diff
                    </summary>
                    <pre className="thin-scroll max-h-40 overflow-auto whitespace-pre-wrap px-3 py-2 text-[10px] leading-relaxed text-slate-400">
                      {diff}
                    </pre>
                  </details>
                )}
              </>
            ) : (
              <div className="grid flex-1 place-items-center px-6 text-center">
                <div>
                  <FileText size={22} className="mx-auto mb-2 text-slate-700" />
                  <div className="text-[11.5px] text-slate-500">
                    Choose a file to view or edit.
                  </div>
                  <div className="mt-1 text-[10px] text-slate-600">
                    {dirWritable
                      ? "Granted folders can be edited and saved here."
                      : "This folder is read-only. Grant write access from the sidebar."}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        <div
          role="separator"
          aria-label="Resize file browser"
          title="Drag to resize"
          onPointerDown={beginResize}
          onPointerMove={doResize}
          onPointerUp={endResize}
          onPointerCancel={endResize}
          className="absolute bottom-0 right-0 z-10 h-4 w-4 cursor-nwse-resize touch-none text-slate-600 hover:text-cyan-300"
        >
          <svg viewBox="0 0 16 16" className="h-4 w-4" aria-hidden="true">
            <path
              d="M15 9v6H9M15 13v2h-2M15 5v2"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.3"
              strokeLinecap="round"
            />
          </svg>
        </div>
      </div>
    </div>
  );
}
