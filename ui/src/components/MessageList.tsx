import { useEffect, useRef } from "react";
import { ChevronRight, Wrench } from "lucide-react";
import { clsx } from "clsx";
import type { Message, ToolRun } from "../types";

function extractPaths(result: string): string[] {
  const paths: string[] = [];
  for (const line of result.split("\n")) {
    const m = line.match(/^\s*-\s+(\/[^\s].*|~\/[^\s].*)$/);
    if (m) paths.push(m[1].trim());
  }
  return Array.from(new Set(paths)).slice(0, 6);
}

function ToolCard({ tool, onPick }: { tool: ToolRun; onPick: (text: string) => void }) {
  const pending = tool.result === undefined;
  const result = tool.result || "";
  const candidates = !pending && !tool.ok ? extractPaths(result) : [];
  const grantMatch = result.match(/Say '([^']+)' to grant (\w+) access/);
  return (
    <details className="group rounded-xl border border-cyan-400/10 bg-black/30">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-xs text-slate-400 transition-colors hover:text-slate-200">
        <Wrench size={12} className="text-cyan-300/70" />
        <span className="font-medium text-slate-300">{tool.name}</span>
        <span
          className={clsx(
            "ml-auto h-1.5 w-1.5 rounded-full",
            pending ? "animate-pulse bg-amber-400" : tool.ok ? "bg-emerald-400" : "bg-rose-400",
          )}
        />
        <ChevronRight size={12} className="transition-transform group-open:rotate-90" />
      </summary>
      <div className="space-y-2 border-t border-cyan-400/10 px-3 py-2">
        <pre className="overflow-x-auto whitespace-pre-wrap break-words text-[11px] leading-relaxed text-slate-500">
          {JSON.stringify(tool.arguments, null, 2)}
        </pre>
        {tool.result !== undefined && (
          <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-black/40 p-2 text-[11px] leading-relaxed text-slate-300">
            {tool.result || "(no output)"}
          </pre>
        )}
        {(grantMatch || candidates.length > 0) && (
          <div className="flex flex-wrap gap-1.5">
            {grantMatch && (
              <button
                onClick={() =>
                  onPick(
                    grantMatch[2] === "read"
                      ? grantMatch[1].replace(/\baccess to\b/, "read access to")
                      : grantMatch[1],
                  )
                }
                className="rounded-md border border-cyan-400/20 bg-cyan-400/10 px-2 py-1 text-[10px] text-cyan-200 hover:bg-cyan-400/20"
              >
                Grant {grantMatch[2] === "read" ? "read" : "write"} access
              </button>
            )}
            {candidates.map((p) => (
              <button
                key={p}
                onClick={() => onPick(`Use the exact path ${p} for my previous request.`)}
                className="max-w-full truncate rounded-md border border-slate-700/60 bg-slate-800/40 px-2 py-1 text-[10px] text-slate-300 hover:border-cyan-400/25 hover:text-cyan-100"
                title={p}
              >
                Use {p}
              </button>
            ))}
          </div>
        )}
      </div>
    </details>
  );
}

const SUGGESTIONS = [
  "What's on my screen?",
  "Open Chrome",
  "Set the volume to 30%",
  "Find my resume PDF",
  "What time is it?",
];

function Empty({ onPick }: { onPick: (text: string) => void }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-6 px-4 text-center fade-in">
      <div>
        <h2 className="text-2xl font-medium tracking-tight text-slate-100">
          Good to see you.
        </h2>
        <p className="mt-2 max-w-sm text-sm leading-relaxed text-slate-500">
          Hold the mic and speak, or type below. I can run things on this computer
          and answer in English or Tamil. Say “I give you access to /path” to unlock
          another folder for reading and writing.
        </p>
      </div>
      <div className="flex max-w-lg flex-wrap justify-center gap-2">
        {SUGGESTIONS.map((s) => (
          <button
            key={s}
            onClick={() => onPick(s)}
            className="rounded-full border border-cyan-400/15 bg-cyan-400/[0.04] px-3.5 py-1.5 text-xs text-slate-400 transition hover:border-cyan-400/30 hover:text-cyan-100"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  );
}

export function MessageList({
  messages,
  onPick,
}: {
  messages: Message[];
  onPick: (text: string) => void;
}) {
  const visible = messages.filter(
    (m) => m.role === "user" || m.content || m.tools?.length,
  );
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [visible.length, visible[visible.length - 1]?.content]);

  return (
    <div className="thin-scroll flex-1 overflow-y-auto px-3 py-5 sm:px-5">
      {visible.length === 0 ? (
        <Empty onPick={onPick} />
      ) : (
        <div className="mx-auto flex max-w-3xl flex-col gap-5">
          {visible.map((message) =>
            message.role === "user" ? (
              <div key={message.id} className="flex justify-end fade-in">
                <div className="max-w-[85%] rounded-2xl rounded-br-md bg-cyan-400/10 px-4 py-2.5 text-[13.5px] leading-relaxed text-cyan-50 ring-1 ring-cyan-300/15">
                  {message.voice && (
                    <div className="mb-1 text-[10px] uppercase tracking-[0.18em] text-cyan-300/50">
                      voice {message.language ? `· ${message.language}` : ""}
                    </div>
                  )}
                  <div className="whitespace-pre-wrap">{message.content}</div>
                </div>
              </div>
            ) : (
              <div key={message.id} className="flex gap-3 fade-in">
                <div className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-cyan-300/25 bg-cyan-400/10 text-[11px] font-semibold text-cyan-200">
                  J
                </div>
                <div className="min-w-0 flex-1 space-y-2">
                  {message.content && (
                    <div
                      className={clsx(
                        "whitespace-pre-wrap text-[13.5px] leading-relaxed text-slate-200",
                        message.streaming && "stream-cursor",
                      )}
                    >
                      {message.content}
                    </div>
                  )}
                  {message.tools?.map((tool) => <ToolCard key={tool.id} tool={tool} onPick={onPick} />)}
                </div>
              </div>
            ),
          )}
        </div>
      )}
      <div ref={endRef} />
    </div>
  );
}
