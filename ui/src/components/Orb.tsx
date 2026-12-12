import type { AppState } from "../types";

const LABEL: Record<AppState, string> = {
  idle: "Standing by",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
};

export function Orb({ state, level }: { state: AppState; level: number }) {
  return (
    <div className="flex flex-col items-center gap-4">
      <div
        className="orb"
        data-state={state}
        style={{ transform: `scale(${1 + Math.min(level, 1) * 0.06})` }}
        aria-hidden
      >
        <div className="orb-ring" />
        <div className="orb-ring" />
        <div className="orb-ring" />
        <div
          className="orb-core"
          style={{ transform: `scale(${1 + Math.min(level, 1) * 0.28})` }}
        />
      </div>
      <div className="flex flex-col items-center gap-1">
        <span className="text-[11px] font-medium uppercase tracking-[0.32em] text-cyan-200/70">
          {LABEL[state]}
        </span>
        <span className="text-[10px] uppercase tracking-[0.2em] text-slate-500">
          {state === "listening" ? "release to send" : "local · private"}
        </span>
      </div>
    </div>
  );
}
