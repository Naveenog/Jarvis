import { useEffect, useRef, useState } from "react";
import { Activity, AudioLines, FolderOpen, RefreshCw, Trash2, Wifi, WifiOff } from "lucide-react";
import { clsx } from "clsx";
import { useJarvis } from "./useJarvis";
import { MessageList } from "./components/MessageList";
import { Composer } from "./components/Composer";
import { SidePanel } from "./components/SidePanel";
import { FileBrowser } from "./components/FileBrowser";

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

export default function App() {
  const j = useJarvis();
  const spaceDown = useRef(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [filesPath, setFilesPath] = useState<string | null>(null);

  const openFiles = (path: string | null) => {
    j.clearDocument();
    setFilesPath(path);
    setFilesOpen(true);
  };

  useEffect(() => {
    if (!j.document) return;
    setFilesPath(j.document.path);
    setFilesOpen(true);
  }, [j.document?.id]);

  useEffect(() => {
    if (!j.panelsClosedAt) return;
    setFilesOpen(false);
    setFilesPath(null);
  }, [j.panelsClosedAt]);

  useEffect(() => {
    const job = j.job;
    if (!job) return;
    if (job.status === "running" || job.status === "playing" || job.status === "paused") return;
    const timer = setTimeout(() => j.clearJob(), 3500);
    return () => clearTimeout(timer);
  }, [j.job?.id, j.job?.status, j.clearJob]);

  const providerNames =
    Object.keys(j.providers).length > 0 ? Object.keys(j.providers) : ["ollama", "lmstudio"];

  const chooseProvider = (provider: string) => {
    const list = j.providers[provider] ?? [];
    j.setModel(provider, list[0]?.id ?? j.active.model);
  };

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        j.stop();
        return;
      }
      if (e.code !== "Space" || e.repeat || isTyping(e.target)) return;
      e.preventDefault();
      spaceDown.current = true;
      j.pttStart();
    };
    const up = (e: KeyboardEvent) => {
      if (e.code !== "Space" || isTyping(e.target)) return;
      if (!spaceDown.current) return;
      spaceDown.current = false;
      e.preventDefault();
      j.pttStop();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [j.pttStart, j.pttStop, j.stop]);

  const stateLabel = {
    idle: "standby",
    listening: "listening",
    thinking: "thinking",
    speaking: "speaking",
  }[j.appState];

  const bannerJob = j.job;
  const pendingApproval = j.pendingApprovals[0];
  const awaitingApproval = Boolean(pendingApproval);
  const bannerKind = bannerJob?.kind ?? j.task?.kind ?? "";
  const bannerTitle = awaitingApproval
    ? "Waiting for approval in the desktop popup"
    : bannerJob?.title ??
      (j.document?.title ? `Writing ${j.document.title}` : j.task?.text ?? "");
  const bannerDetail = awaitingApproval
    ? (pendingApproval?.preview || pendingApproval?.tool || "")
    : bannerJob?.detail ?? "";
  const bannerStatus = bannerJob?.status ?? (j.task ? "running" : "");
  const bannerVisible = Boolean(bannerJob || j.task || pendingApproval);

  return (
    <div className="scanlines relative flex h-full flex-col overflow-hidden bg-[#05080b]">
      <div className="pointer-events-none absolute inset-0 grid-backdrop" />
      <div className="pointer-events-none absolute -top-40 left-1/2 h-[420px] w-[720px] -translate-x-1/2 rounded-full bg-cyan-500/[0.07] blur-[110px]" />
      <div className="pointer-events-none absolute bottom-0 right-0 h-[300px] w-[420px] rounded-full bg-violet-500/[0.05] blur-[110px]" />
      <div className="pointer-events-none absolute inset-0 grid place-items-center">
        <img
          src="/logo-white.png"
          alt=""
          aria-hidden="true"
          className="h-[min(58vw,480px)] w-[min(58vw,480px)] select-none object-contain opacity-[0.035]"
          draggable={false}
        />
      </div>

      {/* header */}
      <header className="relative z-10 flex flex-wrap items-center gap-3 border-b border-cyan-400/10 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <a
            href="https://catalystddm.com"
            target="_blank"
            rel="noreferrer"
            title="Catalyst"
            className="relative grid h-11 w-11 place-items-center rounded-lg transition hover:scale-105 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300/60"
          >
            <img
              src="/logo-white.png"
              alt="Catalyst logo"
              className="h-11 w-11 object-contain drop-shadow-[0_0_10px_rgba(103,232,249,0.18)]"
              draggable={false}
            />
          </a>
          <div className="leading-tight">
            <div className="text-[13px] font-semibold tracking-[0.42em] text-slate-100">
              JARVIS
            </div>
            <div className="text-[9.5px] uppercase tracking-[0.24em] text-slate-500">
              local voice interface
            </div>
          </div>
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <div
            className={clsx(
              "flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] uppercase tracking-[0.14em]",
              j.connected
                ? "border-emerald-400/25 bg-emerald-400/[0.07] text-emerald-300"
                : "border-rose-400/25 bg-rose-400/[0.07] text-rose-300",
            )}
          >
            {j.connected ? <Wifi size={11} /> : <WifiOff size={11} />}
            <span className="hidden sm:inline">{j.connected ? stateLabel : "reconnecting"}</span>
          </div>

          <select
            value={j.active.provider}
            onChange={(e) => chooseProvider(e.target.value)}
            className="rounded-lg border border-slate-700/70 bg-[#0a1218] px-2 py-1.5 text-[11px] text-slate-300 outline-none transition hover:border-cyan-400/30"
            title="Provider"
          >
            {providerNames.map((name) => (
              <option key={name} value={name}>
                {name === "lmstudio" ? "LM Studio" : "Ollama"}
              </option>
            ))}
          </select>

          <select
            value={j.active.model}
            onChange={(e) => j.setModel(j.active.provider, e.target.value)}
            className="max-w-[180px] rounded-lg border border-slate-700/70 bg-[#0a1218] px-2 py-1.5 text-[11px] text-slate-300 outline-none transition hover:border-cyan-400/30"
            title="Model"
          >
            {j.active.model && !j.models.some((m) => m.id === j.active.model) && (
              <option value={j.active.model}>{j.active.model}</option>
            )}
            {j.models.length === 0 && !j.active.model && <option value="">no models found</option>}
            {j.models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>

          <button
            onClick={j.toggleContinuous}
            title="Continuous conversation (Copilot + Right Shift)"
            className={clsx(
              "flex h-8 items-center gap-1.5 rounded-lg border px-2 text-[10px] uppercase tracking-[0.12em] transition",
              j.continuous
                ? "border-emerald-400/35 bg-emerald-400/[0.10] text-emerald-300"
                : "border-slate-700/70 text-slate-500 hover:border-cyan-400/30 hover:text-cyan-300",
            )}
          >
            <AudioLines size={13} />
            <span className="hidden sm:inline">{j.continuous ? "live" : "continuous"}</span>
          </button>

          <button
            onClick={() => openFiles(j.activeProject)}
            title="Browse files"
            className="grid h-8 w-8 place-items-center rounded-lg border border-slate-700/70 text-slate-500 transition hover:border-cyan-400/30 hover:text-cyan-300"
          >
            <FolderOpen size={13} />
          </button>

          <button
            onClick={j.refreshModels}
            title="Refresh models"
            className="grid h-8 w-8 place-items-center rounded-lg border border-slate-700/70 text-slate-500 transition hover:border-cyan-400/30 hover:text-cyan-300"
          >
            <RefreshCw size={13} />
          </button>

          <button
            onClick={j.clear}
            title="Clear conversation"
            className="grid h-8 w-8 place-items-center rounded-lg border border-slate-700/70 text-slate-500 transition hover:border-rose-400/30 hover:text-rose-300"
          >
            <Trash2 size={13} />
          </button>
        </div>
      </header>

      {/* main */}
      <main className="relative z-10 mx-auto grid min-h-0 w-full max-w-7xl flex-1 grid-cols-1 gap-5 px-3 py-4 sm:px-6 lg:grid-cols-[minmax(0,1fr)_286px]">
        <section className="flex min-h-0 flex-col overflow-hidden rounded-3xl border border-cyan-400/10 bg-[#060c11]/55 shadow-[0_20px_80px_-40px_rgba(34,211,238,0.25)] backdrop-blur">
          {bannerVisible && (
            <div className="mx-3 mt-3 rounded-xl border border-cyan-400/15 bg-cyan-400/[0.05] px-3 py-2 sm:mx-4">
              <div className="flex items-center gap-2">
                <Activity
                  size={13}
                  className={clsx(
                    "shrink-0",
                    awaitingApproval
                      ? "text-amber-300"
                      : bannerStatus === "error" || bannerStatus === "stopped"
                        ? "text-rose-300"
                        : bannerStatus === "done"
                          ? "text-emerald-300"
                          : bannerKind === "document"
                            ? "text-violet-300"
                            : bannerKind === "media"
                              ? "text-cyan-300"
                              : "text-cyan-300",
                  )}
                />
                <span className="shrink-0 text-[9.5px] font-semibold uppercase tracking-[0.18em] text-slate-500">
                  {awaitingApproval
                    ? "Approval"
                    : bannerStatus === "done"
                      ? "Done"
                      : bannerStatus === "error"
                        ? "Failed"
                        : bannerStatus === "stopped"
                          ? "Stopped"
                          : bannerKind === "document"
                            ? "Writing"
                            : bannerKind === "media"
                              ? "Playing"
                              : bannerKind === "command"
                                ? "Command"
                                : "Task"}
                </span>
                <span className="min-w-0 flex-1 truncate text-[11.5px] text-slate-200">
                  {bannerTitle}
                </span>
                {bannerKind === "document" && j.document && (
                  <span className="shrink-0 rounded-md border border-violet-400/25 bg-violet-400/10 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wide text-violet-200">
                    {j.document.format}
                  </span>
                )}
              </div>
              {bannerDetail && (
                <div className="mt-1 truncate pl-[21px] font-mono text-[10px] text-slate-500">
                  {bannerDetail}
                </div>
              )}
              {bannerJob?.progress !== null && bannerJob?.progress !== undefined && (
                <div className="mt-1.5 h-0.5 overflow-hidden rounded-full bg-white/5">
                  <div
                    className="h-full rounded-full bg-cyan-300/70 transition-[width] duration-300"
                    style={{ width: `${Math.round((bannerJob.progress ?? 0) * 100)}%` }}
                  />
                </div>
              )}
            </div>
          )}
          <MessageList
            messages={j.messages}
            onPick={j.chat}
          />

          <Composer
            state={j.appState}
            level={j.level}
            connected={j.connected}
            onSend={j.chat}
            onPttStart={j.pttStart}
            onPttStop={j.pttStop}
            onStop={j.stop}
          />
        </section>

        <SidePanel
          state={j.appState}
          level={j.level}
          active={j.active}
          connected={j.connected}
          grants={j.grants}
          fileEvents={j.fileEvents}
          activeProject={j.activeProject}
          onGrant={j.grantAccess}
          onRevoke={j.revokeAccess}
          onSetProject={j.setProject}
          onBrowse={() => openFiles(j.activeProject)}
          onOpenFile={(path) => openFiles(path)}
        />
      </main>

      <FileBrowser
        open={filesOpen}
        onClose={() => setFilesOpen(false)}
        initialPath={filesPath}
        activeProject={j.activeProject}
        liveDocument={j.document}
      />

      {j.toast && (
        <div
          className={clsx(
            "toast-in fixed bottom-28 left-1/2 z-50 -translate-x-1/2 rounded-xl border px-4 py-2 text-xs shadow-xl backdrop-blur",
            j.toast.kind === "error"
              ? "border-rose-400/30 bg-rose-950/80 text-rose-100"
              : "border-cyan-400/25 bg-cyan-950/80 text-cyan-100",
          )}
          role="status"
          onClick={j.dismissToast}
        >
          {j.toast.text}
        </div>
      )}
    </div>
  );
}
