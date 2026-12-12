import { useEffect, useState, type FormEvent } from "react";
import {
  AudioLines,
  Cpu,
  Ear,
  FilePenLine,
  FileText,
  Folder,
  FolderKey,
  FolderOpen,
  MonitorSmartphone,
  Plus,
  ShieldCheck,
  Volume2,
  X,
  Zap,
} from "lucide-react";
import { clsx } from "clsx";
import { Orb } from "./Orb";
import type { AccessGrant, AppState, FileEvent } from "../types";

type Health = {
  providers: Record<string, boolean>;
  stt: string;
  tts: string;
  state: string;
};

function Row({
  label,
  ok,
  detail,
}: {
  label: string;
  ok: boolean | null;
  detail?: string;
}) {
  return (
    <div className="flex items-center justify-between gap-3 py-1.5">
      <span className="text-[11.5px] text-slate-400">{label}</span>
      <span className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-slate-500">
        {detail}
        <span
          className={clsx(
            "h-1.5 w-1.5 rounded-full",
            ok === null ? "bg-slate-600" : ok ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,.8)]" : "bg-rose-400/80",
          )}
        />
      </span>
    </div>
  );
}

const CAPABILITIES = [
  "open apps & URLs",
  "type & press keys",
  "read / write files",
  "web search",
  "volume & media",
  "brightness",
  "screenshots",
  "notifications",
  "clipboard",
  "lock screen",
  "shell (approved)",
  "memory",
];

function FileEventRow({ event, onOpen }: { event: FileEvent; onOpen: (path: string) => void }) {
  const Icon = event.action === "read" ? FileText : FilePenLine;
  return (
    <details className="group rounded-lg border border-slate-700/40 bg-slate-900/30">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-2 py-1.5 text-[10.5px] text-slate-400 transition hover:text-slate-200">
        <Icon size={11} className={event.action === "read" ? "text-slate-500" : "text-emerald-300/80"} />
        <span className="min-w-0 flex-1 truncate" title={event.path}>
          {event.display || event.path}
        </span>
        <span className="shrink-0 text-[9px] uppercase tracking-wide text-slate-600">
          {event.action}
        </span>
      </summary>
      <div className="space-y-1 border-t border-slate-700/40 px-2 py-1.5">
        {event.summary && <div className="text-[10px] text-slate-500">{event.summary}</div>}
        <button
          type="button"
          onClick={() => onOpen(event.path)}
          className="inline-flex items-center gap-1 rounded border border-slate-700/60 px-1.5 py-0.5 text-[9.5px] text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-200"
        >
          <FolderOpen size={10} /> Open in editor
        </button>
        {event.diff ? (
          <pre className="thin-scroll max-h-40 overflow-auto whitespace-pre-wrap rounded bg-black/40 p-2 text-[9.5px] leading-relaxed text-slate-400">
            {event.diff}
          </pre>
        ) : null}
      </div>
    </details>
  );
}

export function SidePanel({
  state,
  level,
  active,
  connected,
  grants,
  fileEvents,
  activeProject,
  onGrant,
  onRevoke,
  onSetProject,
  onBrowse,
  onOpenFile,
}: {
  state: AppState;
  level: number;
  active: { provider: string; model: string };
  connected: boolean;
  grants: AccessGrant[];
  fileEvents: FileEvent[];
  activeProject: string | null;
  onGrant: (path: string, mode: "read" | "write") => void;
  onRevoke: (id: number) => void;
  onSetProject: (path: string | null) => void;
  onBrowse: () => void;
  onOpenFile: (path: string) => void;
}) {
  const [health, setHealth] = useState<Health | null>(null);
  const [path, setPath] = useState("");
  const [mode, setMode] = useState<"read" | "write">("write");
  const [projectPath, setProjectPath] = useState("");

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const res = await fetch("/api/health");
        const data = (await res.json()) as Health;
        if (alive) setHealth(data);
      } catch {
        if (alive) setHealth(null);
      }
    };
    load();
    const timer = window.setInterval(load, 8000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const value = path.trim();
    if (!value) return;
    onGrant(value, mode);
    setPath("");
  };

  const submitProject = (event: FormEvent) => {
    event.preventDefault();
    const value = projectPath.trim();
    if (!value) return;
    onSetProject(value);
    setProjectPath("");
  };

  return (
    <aside className="thin-scroll hidden min-h-0 flex-col gap-4 overflow-y-auto pr-1 lg:flex">
      <div className="flex flex-col items-center rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-6 backdrop-blur">
        <Orb state={state} level={level} />
      </div>

      <div className="rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-4 backdrop-blur">
        <div className="mb-1 flex items-center gap-2 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
          <Zap size={11} className="text-cyan-300/70" /> Systems
        </div>
        <Row label="Interface" ok={connected} detail={connected ? "link" : "offline"} />
        <Row
          label="Ollama"
          ok={health ? Boolean(health.providers?.ollama) : null}
          detail=":11434"
        />
        <Row
          label="LM Studio"
          ok={health ? Boolean(health.providers?.lmstudio) : null}
          detail=":1234"
        />
        <Row
          label="Speech input"
          ok={health ? health.stt === "ready" : null}
          detail={health?.stt ?? "…"}
        />
        <Row
          label="Voice output"
          ok={health ? health.tts === "ready" : null}
          detail={health?.tts ?? "…"}
        />
      </div>

      <div className="rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-4 backdrop-blur">
        <div className="mb-2 flex items-center gap-2 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
          <Folder size={11} className="text-cyan-300/70" /> Active project
        </div>
        <div className="mb-2 flex items-center gap-2 rounded-lg border border-slate-700/40 bg-slate-900/30 px-2 py-1.5 text-[10.5px]">
          <span className="min-w-0 flex-1 truncate text-slate-300" title={activeProject ?? ""}>
            {activeProject || "none — mention a folder to use as context"}
          </span>
          {activeProject && (
            <button
              type="button"
              onClick={() => onSetProject(null)}
              className="shrink-0 rounded p-0.5 text-slate-500 hover:bg-slate-700/50 hover:text-slate-200"
              title="Clear active project"
            >
              <X size={11} />
            </button>
          )}
        </div>
        <form onSubmit={submitProject} className="flex gap-1.5">
          <input
            value={projectPath}
            onChange={(event) => setProjectPath(event.target.value)}
            placeholder="jarvis or ~/projects/app"
            className="min-w-0 flex-1 rounded-lg border border-slate-700/60 bg-black/30 px-2 py-1.5 text-[10.5px] text-slate-200 outline-none placeholder:text-slate-600 focus:border-cyan-400/30"
          />
          <button
            type="submit"
            className="rounded-lg border border-cyan-400/20 bg-cyan-400/10 px-2 py-1.5 text-[10.5px] text-cyan-200 hover:bg-cyan-400/20"
          >
            Use
          </button>
        </form>
        <button
          type="button"
          onClick={onBrowse}
          className="mt-1.5 flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-700/60 py-1.5 text-[10.5px] text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-200"
        >
          <FolderOpen size={12} /> Browse files
        </button>
      </div>

      <div className="rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-4 backdrop-blur">
        <div className="mb-2 flex items-center gap-2 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
          <ShieldCheck size={11} className="text-cyan-300/70" /> File access
        </div>

        <form onSubmit={submit} className="space-y-1.5">
          <div className="flex gap-1.5">
            <input
              value={path}
              onChange={(event) => setPath(event.target.value)}
              placeholder="/path or ~/folder"
              className="min-w-0 flex-1 rounded-lg border border-slate-700/60 bg-black/30 px-2 py-1.5 text-[10.5px] text-slate-200 outline-none placeholder:text-slate-600 focus:border-cyan-400/30"
            />
            <select
              value={mode}
              onChange={(event) => setMode(event.target.value as "read" | "write")}
              className="rounded-lg border border-slate-700/60 bg-black/30 px-1.5 py-1.5 text-[10px] text-slate-300 outline-none focus:border-cyan-400/30"
            >
              <option value="write">write</option>
              <option value="read">read</option>
            </select>
            <button
              type="submit"
              disabled={!path.trim()}
              title="Grant access"
              className="grid h-[29px] w-[29px] shrink-0 place-items-center rounded-lg border border-cyan-400/20 bg-cyan-400/10 text-cyan-200 transition hover:bg-cyan-400/20 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Plus size={13} />
            </button>
          </div>
          <div className="text-[9.5px] leading-relaxed text-slate-600">
            Or say “I give you access to /absolute/path”.
          </div>
        </form>

        <div className="mt-2.5 space-y-1.5">
          {grants.length === 0 ? (
            <div className="flex items-center gap-2 rounded-lg border border-dashed border-slate-700/50 px-2 py-2 text-[10px] text-slate-600">
              <FolderKey size={12} /> No extra folders granted.
            </div>
          ) : (
            grants.map((grant) => (
              <div
                key={grant.id}
                className="group flex items-center gap-2 rounded-lg border border-cyan-400/10 bg-cyan-400/[0.03] px-2 py-1.5"
              >
                {grant.is_dir ? (
                  <Folder size={11} className="shrink-0 text-cyan-300/60" />
                ) : (
                  <FileText size={11} className="shrink-0 text-cyan-300/60" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[10.5px] text-slate-200" title={grant.path}>
                    {grant.display || grant.path}
                  </div>
                  <div className="text-[8.5px] uppercase tracking-wide text-slate-600">
                    {grant.mode}
                    {grant.source === "voice" ? " · voice" : ""}
                  </div>
                </div>
                <button
                  onClick={() => onRevoke(grant.id)}
                  title="Revoke access"
                  className="shrink-0 rounded p-0.5 text-slate-600 opacity-60 transition hover:text-rose-300 group-hover:opacity-100"
                >
                  <X size={11} />
                </button>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-4 backdrop-blur">
        <div className="mb-2 flex items-center gap-2 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
          <FilePenLine size={11} className="text-cyan-300/70" /> File activity
        </div>
        <div className="space-y-1.5">
          {fileEvents.length === 0 ? (
            <div className="text-[10px] text-slate-600">Changes will appear here in real time.</div>
          ) : (
            fileEvents.map((event) => (
              <FileEventRow key={event.id} event={event} onOpen={onOpenFile} />
            ))
          )}
        </div>
      </div>

      <div className="rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-4 backdrop-blur">
        <div className="mb-2 flex items-center gap-2 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
          <Cpu size={11} className="text-cyan-300/70" /> Active model
        </div>
        <div className="truncate text-[12.5px] font-medium text-slate-200">
          {active.model || "none selected"}
        </div>
        <div className="mt-0.5 text-[10px] uppercase tracking-[0.16em] text-cyan-300/50">
          {active.provider}
        </div>
      </div>

      <div className="min-h-0 flex-1 rounded-3xl border border-cyan-400/10 bg-[#070d12]/70 p-4 backdrop-blur">
        <div className="mb-2 flex items-center gap-2 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
          <MonitorSmartphone size={11} className="text-cyan-300/70" /> Capabilities
        </div>
        <div className="flex flex-wrap gap-1.5">
          {CAPABILITIES.map((cap) => (
            <span
              key={cap}
              className="rounded-md border border-slate-700/50 bg-slate-800/30 px-1.5 py-0.5 text-[10px] text-slate-400"
            >
              {cap}
            </span>
          ))}
        </div>
        <div className="mt-4 flex items-start gap-2 rounded-xl border border-cyan-400/10 bg-cyan-400/[0.03] p-2.5 text-[10.5px] leading-relaxed text-slate-500">
          {state === "speaking" ? (
            <><Volume2 size={13} className="mt-0.5 shrink-0 text-cyan-300/70" /> Say “stop” or press the stop button to interrupt.</>
          ) : state === "listening" ? (
            <><Ear size={13} className="mt-0.5 shrink-0 text-emerald-300/70" /> Release the mic to send your request.</>
          ) : (
            <><AudioLines size={13} className="mt-0.5 shrink-0 text-cyan-300/70" /> Risky actions ask for approval in the desktop popup before running.</>
          )}
        </div>
      </div>
    </aside>
  );
}
