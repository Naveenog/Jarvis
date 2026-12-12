import { useState } from "react";
import { Mic, Send, Square } from "lucide-react";
import { clsx } from "clsx";
import type { AppState } from "../types";

export function Composer({
  state,
  level,
  connected,
  onSend,
  onPttStart,
  onPttStop,
  onStop,
}: {
  state: AppState;
  level: number;
  connected: boolean;
  onSend: (text: string) => void;
  onPttStart: () => void;
  onPttStop: () => void;
  onStop: () => void;
}) {
  const [text, setText] = useState("");
  const listening = state === "listening";
  const busy = state === "thinking" || state === "speaking";
  const presence = {
    idle: {
      dot: "bg-cyan-300/80",
      ping: "bg-cyan-300/50",
      label: "Jarvis · standby",
    },
    listening: {
      dot: "bg-emerald-300",
      ping: "bg-emerald-300/50",
      label: "Jarvis · listening",
    },
    thinking: {
      dot: "bg-violet-300",
      ping: "bg-violet-300/50",
      label: "Jarvis · thinking",
    },
    speaking: {
      dot: "bg-cyan-200",
      ping: "bg-cyan-200/50",
      label: "Jarvis · speaking",
    },
  }[state];

  const submit = () => {
    const value = text.trim();
    if (!value) return;
    setText("");
    onSend(value);
  };

  return (
    <div className="border-t border-cyan-400/10 bg-black/20 p-3 sm:p-4">
      <div className="mx-auto max-w-3xl">
        <div className="flex items-end gap-2 rounded-2xl border border-cyan-400/15 bg-[#081017]/80 p-2 shadow-[0_0_40px_-20px_rgba(34,211,238,0.4)] focus-within:border-cyan-300/30">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            rows={1}
            placeholder={
              connected
                ? "Ask Jarvis anything… or say “I give you access to /path”"
                : "Reconnecting to Jarvis…"
            }
            className="thin-scroll max-h-40 min-h-[38px] flex-1 resize-none bg-transparent px-2.5 py-2 text-[13.5px] leading-relaxed text-slate-100 outline-none placeholder:text-slate-600"
          />

          {busy && (
            <button
              onClick={onStop}
              title="Stop"
              className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-rose-400/10 text-rose-300 ring-1 ring-rose-400/25 transition hover:bg-rose-400/20"
            >
              <Square size={15} fill="currentColor" />
            </button>
          )}

          <button
            onPointerDown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId);
              onPttStart();
            }}
            onPointerUp={() => onPttStop()}
            onPointerCancel={() => onPttStop()}
            disabled={!connected}
            title="Hold to talk (or hold Space / the Copilot key)"
            className={clsx(
              "relative grid h-10 w-10 shrink-0 place-items-center rounded-xl ring-1 transition",
              listening
                ? "bg-emerald-400/20 text-emerald-200 ring-emerald-300/40"
                : "bg-cyan-400/10 text-cyan-200 ring-cyan-300/25 hover:bg-cyan-400/20",
              !connected && "opacity-40",
            )}
          >
            {listening && (
              <span className="absolute inset-0 animate-ping rounded-xl bg-emerald-400/10" />
            )}
            <Mic size={16} />
          </button>

          <button
            onClick={submit}
            disabled={!text.trim() || !connected}
            title="Send"
            className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-cyan-300 text-[#04141a] transition hover:bg-cyan-200 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-500"
          >
            <Send size={15} />
          </button>
        </div>

        <div className="mt-2 flex items-center justify-between px-1">
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2">
              <span className="relative flex h-2 w-2">
                {state !== "idle" && (
                  <span
                    className={clsx(
                      "absolute inline-flex h-full w-full animate-ping rounded-full opacity-60",
                      presence.ping,
                    )}
                  />
                )}
                <span
                  className={clsx(
                    "relative inline-flex h-2 w-2 rounded-full",
                    presence.dot,
                  )}
                />
              </span>
              <span className="text-[10px] uppercase tracking-[0.16em] text-slate-500">
                {presence.label}
              </span>
            </div>
            <div className="flex h-5 items-end gap-[3px]" aria-hidden>
              {[0.5, 0.9, 0.65, 1, 0.75, 0.55, 0.85].map((factor, i) => (
                <span
                  key={i}
                  className={clsx(
                    "w-[3px] rounded-full transition-[height] duration-75",
                    listening
                      ? "bg-emerald-300/80"
                      : state === "speaking"
                        ? "bg-cyan-300/70"
                        : "bg-slate-700",
                  )}
                  style={{
                    height: listening
                      ? `${4 + Math.min(1, level * factor) * 14}px`
                      : state === "speaking"
                        ? `${6 + (i % 3) * 3}px`
                        : "4px",
                  }}
                />
              ))}
            </div>
          </div>
          <p className="text-[10px] tracking-wide text-slate-600">
            Enter to send · hold mic or <kbd className="rounded bg-slate-800/80 px-1 py-0.5 text-slate-400">Copilot</kbd> to talk
          </p>
        </div>
      </div>
    </div>
  );
}
