import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import type {
  AccessGrant,
  AppState,
  Approval,
  DocumentSession,
  FileEvent,
  JobInfo,
  Message,
  ModelInfo,
  Providers,
  TaskInfo,
  Toast,
  ToolRun,
} from "./types";

type State = {
  connected: boolean;
  appState: AppState;
  level: number;
  messages: Message[];
  providers: Providers;
  active: { provider: string; model: string };
  approvals: Approval[];
  grants: AccessGrant[];
  fileEvents: FileEvent[];
  activeProject: string | null;
  stt: string;
  tts: string;
  task: TaskInfo | null;
  job: JobInfo | null;
  continuous: boolean;
  document: DocumentSession | null;
  toast: Toast | null;
  panelsClosedAt: number;
};

type Action =
  | { type: "connected"; value: boolean }
  | { type: "state"; value: AppState }
  | { type: "level"; value: number }
  | { type: "ready"; provider: string; model: string; stt: string; tts: string }
  | { type: "models"; providers: Providers; active?: { provider: string; model: string } }
  | { type: "models_active"; provider: string; model: string }
  | { type: "status"; stt?: string; tts?: string }
  | { type: "user"; text: string; language?: string; voice?: boolean }
  | { type: "token"; text: string }
  | { type: "done"; text?: string }
  | { type: "stopped" }
  | { type: "tool_call"; id: string; name: string; arguments: Record<string, unknown> }
  | { type: "tool_result"; id: string; ok: boolean; result: string }
  | { type: "approval"; approval: Approval }
  | { type: "approval_resolved"; id: string; approved: boolean }
  | { type: "access"; grants: AccessGrant[] }
  | { type: "access_granted"; grant: AccessGrant }
  | { type: "access_revoked"; ids?: number[]; paths?: string[] }
  | { type: "file_events"; events: FileEvent[] }
  | { type: "file_event"; event: FileEvent }
  | { type: "project"; activeProject: string | null }
  | { type: "cleared" }
  | { type: "task"; task: TaskInfo | null }
  | { type: "job"; job: JobInfo | null }
  | { type: "continuous"; enabled: boolean }
  | { type: "document_start"; session: DocumentSession }
  | { type: "document_token"; id: string; text: string }
  | { type: "document_done"; id: string; patch: Partial<DocumentSession> }
  | { type: "document_error"; id: string; message: string }
  | { type: "document_clear" }
  | { type: "close_panels" }
  | { type: "toast"; toast: Toast | null };

const initial: State = {
  connected: false,
  appState: "idle",
  level: 0,
  messages: [],
  providers: {},
  active: { provider: "ollama", model: "" },
  approvals: [],
  grants: [],
  fileEvents: [],
  activeProject: null,
  stt: "idle",
  tts: "disabled",
  task: null,
  job: null,
  continuous: false,
  document: null,
  toast: null,
  panelsClosedAt: 0,
};

const uid = () => Math.random().toString(36).slice(2, 10);

function ensureAssistant(messages: Message[]): Message[] {
  const last = messages[messages.length - 1];
  if (last && last.role === "assistant" && last.streaming) return messages;
  return [
    ...messages,
    { id: uid(), role: "assistant", content: "", streaming: true, tools: [], approvals: [] },
  ];
}

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case "connected":
      return { ...state, connected: action.value };
    case "state":
      return { ...state, appState: action.value };
    case "level":
      return { ...state, level: action.value };
    case "ready":
      return {
        ...state,
        active: { provider: action.provider, model: action.model },
        stt: action.stt,
        tts: action.tts,
      };
    case "models":
      return {
        ...state,
        providers: action.providers,
        active: action.active ?? state.active,
      };
    case "models_active":
      return { ...state, active: { provider: action.provider, model: action.model } };
    case "status":
      return { ...state, stt: action.stt ?? state.stt, tts: action.tts ?? state.tts };
    case "user":
      return {
        ...state,
        messages: [
          ...state.messages,
          {
            id: uid(),
            role: "user",
            content: action.text,
            language: action.language,
            voice: action.voice,
          },
        ],
      };
    case "token": {
      const messages = ensureAssistant(state.messages);
      const last = messages[messages.length - 1];
      return {
        ...state,
        messages: [
          ...messages.slice(0, -1),
          { ...last, content: last.content + action.text },
        ],
      };
    }
    case "done": {
      const messages = [...state.messages];
      const last = messages[messages.length - 1];
      if (last && last.role === "assistant" && last.streaming) {
        messages[messages.length - 1] = {
          ...last,
          content: last.content || action.text || "",
          streaming: false,
        };
      }
      return { ...state, messages };
    }
    case "stopped": {
      const messages = state.messages.map((m) =>
        m.streaming ? { ...m, streaming: false } : m,
      );
      const document = state.document
        ? {
            ...state.document,
            streaming: false,
            note: state.document.done
              ? state.document.note
              : "Stopped before saving. You can keep editing and press Save.",
          }
        : null;
      return { ...state, messages, appState: "idle", task: null, document };
    }
    case "tool_call": {
      const messages = ensureAssistant(state.messages);
      const last = messages[messages.length - 1];
      const tool: ToolRun = { id: action.id, name: action.name, arguments: action.arguments };
      return {
        ...state,
        messages: [...messages.slice(0, -1), { ...last, tools: [...(last.tools ?? []), tool] }],
      };
    }
    case "tool_result": {
      const messages = state.messages.map((m) => {
        if (!m.tools?.some((t) => t.id === action.id)) return m;
        return {
          ...m,
          tools: m.tools.map((t) =>
            t.id === action.id ? { ...t, ok: action.ok, result: action.result } : t,
          ),
        };
      });
      return { ...state, messages };
    }
    case "approval": {
      const messages = ensureAssistant(state.messages);
      const last = messages[messages.length - 1];
      const approvals = [...state.approvals, action.approval];
      return {
        ...state,
        approvals,
        messages: [
          ...messages.slice(0, -1),
          { ...last, approvals: [...(last.approvals ?? []), action.approval] },
        ],
      };
    }
    case "approval_resolved": {
      const mark = (a: Approval): Approval =>
        a.id === action.id ? { ...a, resolved: action.approved ? "approved" : "denied" } : a;
      return {
        ...state,
        approvals: state.approvals.map(mark),
        messages: state.messages.map((m) =>
          m.approvals?.some((a) => a.id === action.id)
            ? { ...m, approvals: m.approvals.map(mark) }
            : m,
        ),
      };
    }
    case "access":
      return { ...state, grants: action.grants };
    case "access_granted": {
      const rest = state.grants.filter(
        (grant) => grant.id !== action.grant.id && grant.path !== action.grant.path,
      );
      return { ...state, grants: [...rest, action.grant].sort((a, b) => a.path.localeCompare(b.path)) };
    }
    case "access_revoked": {
      const ids = new Set(action.ids ?? []);
      const paths = new Set(action.paths ?? []);
      return {
        ...state,
        grants: state.grants.filter((grant) => !ids.has(grant.id) && !paths.has(grant.path)),
      };
    }
    case "file_events":
      return { ...state, fileEvents: action.events.slice(0, 12) };
    case "file_event":
      return { ...state, fileEvents: [action.event, ...state.fileEvents].slice(0, 12) };
    case "project":
      return { ...state, activeProject: action.activeProject };
    case "cleared":
      return { ...state, messages: [], approvals: [], task: null, job: null, document: null };
    case "task":
      return { ...state, task: action.task };
    case "job":
      return { ...state, job: action.job, task: action.job ? state.task : null };
    case "continuous":
      return { ...state, continuous: action.enabled };
    case "document_start":
      return { ...state, document: action.session };
    case "document_token":
      return state.document && state.document.id === action.id
        ? { ...state, document: { ...state.document, content: state.document.content + action.text } }
        : state;
    case "document_done":
      return state.document && state.document.id === action.id
        ? {
            ...state,
            document: {
              ...state.document,
              ...action.patch,
              streaming: false,
              done: true,
            },
          }
        : state;
    case "document_error":
      return state.document && state.document.id === action.id
        ? {
            ...state,
            document: {
              ...state.document,
              streaming: false,
              error: action.message,
            },
          }
        : state;
    case "document_clear":
      return { ...state, document: null };
    case "close_panels":
      return { ...state, document: null, panelsClosedAt: Date.now() };
    case "toast":
      return { ...state, toast: action.toast };
    default:
      return state;
  }
}

export function useJarvis() {
  const [state, dispatch] = useReducer(reducer, initial);
  const wsRef = useRef<WebSocket | null>(null);
  const retryRef = useRef<number | undefined>(undefined);
  const activeRef = useRef(state.active);
  const toastTimer = useRef<number | undefined>(undefined);
  const [toast, setToast] = useState<Toast | null>(null);

  useEffect(() => {
    activeRef.current = state.active;
  }, [state.active]);

  const notify = useCallback((kind: "info" | "error", text: string) => {
    window.clearTimeout(toastTimer.current);
    setToast({ id: Date.now(), kind, text });
    toastTimer.current = window.setTimeout(() => setToast(null), 4500);
  }, []);

  const handle = useCallback(
    (event: Record<string, unknown>) => {
      switch (event.type) {
        case "ready":
          dispatch({
            type: "ready",
            provider: String(event.provider),
            model: String(event.model),
            stt: String(event.stt ?? "idle"),
            tts: String(event.tts ?? "disabled"),
          });
          if (typeof event.continuous === "boolean") {
            dispatch({ type: "continuous", enabled: event.continuous });
          }
          if (event.job && typeof event.job === "object") {
            dispatch({ type: "job", job: event.job as JobInfo });
          }
          dispatch({
            type: "access",
            grants: Array.isArray(event.grants) ? (event.grants as AccessGrant[]) : [],
          });
          dispatch({
            type: "file_events",
            events: Array.isArray(event.file_events) ? (event.file_events as FileEvent[]) : [],
          });
          dispatch({
            type: "project",
            activeProject: event.active_project ? String(event.active_project) : null,
          });
          break;
        case "models":
          dispatch({
            type: "models",
            providers: (event.providers ?? {}) as Providers,
            active: event.active as { provider: string; model: string } | undefined,
          });
          break;
        case "models_active":
          dispatch({
            type: "models_active",
            provider: String(event.provider),
            model: String(event.model),
          });
          break;
        case "state":
          dispatch({ type: "state", value: event.state as AppState });
          break;
        case "level":
          dispatch({ type: "level", value: Number(event.value) || 0 });
          break;
        case "status":
          dispatch({ type: "status", stt: event.stt as string | undefined, tts: event.tts as string | undefined });
          break;
        case "transcript":
          dispatch({
            type: "user",
            text: String(event.text),
            language: event.language ? String(event.language) : undefined,
            voice: true,
          });
          break;
        case "token":
          dispatch({ type: "token", text: String(event.text) });
          break;
        case "done":
          dispatch({ type: "done", text: event.text ? String(event.text) : undefined });
          break;
        case "stopped":
          dispatch({ type: "stopped" });
          break;
        case "tool_call":
          dispatch({
            type: "tool_call",
            id: String(event.id),
            name: String(event.name),
            arguments: (event.arguments ?? {}) as Record<string, unknown>,
          });
          break;
        case "tool_result":
          dispatch({
            type: "tool_result",
            id: String(event.id),
            ok: Boolean(event.ok),
            result: String(event.result ?? ""),
          });
          break;
        case "approval_request":
          dispatch({
            type: "approval",
            approval: {
              id: String(event.id),
              tool: String(event.tool),
              arguments: (event.arguments ?? {}) as Record<string, unknown>,
              preview: String(event.preview ?? ""),
              risk: String(event.risk ?? "confirm"),
            },
          });
          break;
        case "approval_resolved":
          dispatch({
            type: "approval_resolved",
            id: String(event.id),
            approved: Boolean(event.approved),
          });
          break;
        case "access":
          dispatch({
            type: "access",
            grants: Array.isArray(event.grants) ? (event.grants as AccessGrant[]) : [],
          });
          break;
        case "access_granted":
          if (event.grant) {
            dispatch({ type: "access_granted", grant: event.grant as AccessGrant });
            notify("info", String(event.message ?? "File access granted."));
          }
          break;
        case "access_revoked":
          dispatch({
            type: "access_revoked",
            ids: Array.isArray(event.ids) ? (event.ids as number[]) : [],
            paths: Array.isArray(event.paths) ? (event.paths as string[]) : [],
          });
          notify("info", String(event.message ?? "File access revoked."));
          break;
        case "file_event":
          if (event.event) {
            dispatch({ type: "file_event", event: event.event as FileEvent });
          }
          break;
        case "project":
          dispatch({
            type: "project",
            activeProject: event.active_project ? String(event.active_project) : null,
          });
          if (event.message) notify("info", String(event.message));
          break;
        case "task":
          dispatch({
            type: "task",
            task: event.text
              ? { text: String(event.text), kind: String(event.kind ?? "chat") }
              : null,
          });
          break;
        case "job":
          dispatch({
            type: "job",
            job: event.job && typeof event.job === "object" ? (event.job as JobInfo) : null,
          });
          break;
        case "continuous":
          dispatch({ type: "continuous", enabled: Boolean(event.enabled) });
          break;
        case "document_start":
          dispatch({
            type: "document_start",
            session: {
              id: String(event.id),
              path: String(event.path),
              display: String(event.display ?? event.path),
              title: String(event.title ?? "Document"),
              format: String(event.format ?? "md"),
              finalPath: event.final_path ? String(event.final_path) : undefined,
              finalDisplay: event.final_display ? String(event.final_display) : undefined,
              content: "",
              streaming: true,
              done: false,
              note: event.note ? String(event.note) : undefined,
              error: null,
            },
          });
          break;
        case "document_token":
          dispatch({
            type: "document_token",
            id: String(event.id),
            text: String(event.text ?? ""),
          });
          break;
        case "document_done":
          dispatch({
            type: "document_done",
            id: String(event.id),
            patch: {
              path: String(event.path),
              display: String(event.display ?? event.path),
              finalPath: event.final_path ? String(event.final_path) : undefined,
              finalDisplay: event.final_display ? String(event.final_display) : undefined,
              content: String(event.content ?? ""),
              exported: Boolean(event.exported),
              note: event.note ? String(event.note) : undefined,
              error: event.error ? String(event.error) : null,
            },
          });
          break;
        case "document_error":
          dispatch({
            type: "document_error",
            id: String(event.id),
            message: String(event.message ?? "Document writing failed."),
          });
          notify("error", String(event.message ?? "Document writing failed."));
          break;
        case "cleared":
          dispatch({ type: "cleared" });
          break;
        case "close_panels":
          dispatch({ type: "close_panels" });
          break;
        case "info":
          notify("info", String(event.message));
          break;
        case "error":
          notify("error", String(event.message));
          dispatch({ type: "done" });
          break;
        case "pong":
          break;
        default:
          break;
      }
    },
    [notify],
  );

  useEffect(() => {
    let closed = false;

    const connect = () => {
      if (closed) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        dispatch({ type: "connected", value: true });
        const saved = localStorage.getItem("jarvis.active");
        if (saved) {
          try {
            const active = JSON.parse(saved) as { provider: string; model: string };
            ws.send(JSON.stringify({ type: "set_model", ...active }));
          } catch {
            /* ignore */
          }
        }
      };
      ws.onmessage = (e) => {
        try {
          handle(JSON.parse(e.data));
        } catch {
          /* ignore malformed frames */
        }
      };
      ws.onclose = () => {
        dispatch({ type: "connected", value: false });
        dispatch({ type: "state", value: "idle" });
        if (!closed) retryRef.current = window.setTimeout(connect, 1500);
      };
      ws.onerror = () => ws.close();
    };

    connect();
    return () => {
      closed = true;
      window.clearTimeout(retryRef.current);
      wsRef.current?.close();
    };
  }, [handle]);

  const send = useCallback((payload: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  }, []);

  const chat = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      dispatch({ type: "user", text: trimmed });
      dispatch({ type: "state", value: "thinking" });
      dispatch({ type: "task", task: { text: trimmed, kind: "chat" } });
      const { provider, model } = activeRef.current;
      send({ type: "chat", text: trimmed, provider, model });
    },
    [send],
  );

  const pttStart = useCallback(() => {
    send({ type: "ptt_start" });
  }, [send]);

  const pttStop = useCallback(() => {
    send({ type: "ptt_stop" });
  }, [send]);

  const toggleContinuous = useCallback(() => {
    send({ type: "continuous_toggle" });
  }, [send]);

  const clearJob = useCallback(() => {
    dispatch({ type: "job", job: null });
  }, []);

  const stop = useCallback(() => {
    send({ type: "stop" });
  }, [send]);

  const clearDocument = useCallback(() => {
    dispatch({ type: "document_clear" });
  }, []);

  const approve = useCallback(
    (id: string, approved: boolean) => {
      send({ type: "approval", id, approved });
      dispatch({ type: "approval_resolved", id, approved });
    },
    [send],
  );

  const setModel = useCallback(
    (provider: string, model: string) => {
      dispatch({ type: "models_active", provider, model });
      localStorage.setItem("jarvis.active", JSON.stringify({ provider, model }));
      send({ type: "set_model", provider, model });
    },
    [send],
  );

  const grantAccess = useCallback(
    (path: string, mode: "read" | "write") => {
      if (!send({ type: "grant_access", path, mode })) {
        notify("error", "Not connected to Jarvis.");
      }
    },
    [send, notify],
  );

  const revokeAccess = useCallback(
    (id: number) => {
      if (!send({ type: "revoke_access", id })) {
        notify("error", "Not connected to Jarvis.");
      }
    },
    [send, notify],
  );

  const setProject = useCallback(
    (path: string | null) => {
      if (!send({ type: "set_project", path: path ?? "" })) {
        notify("error", "Not connected to Jarvis.");
      }
    },
    [send, notify],
  );

  const clear = useCallback(() => {
    send({ type: "clear" });
    dispatch({ type: "cleared" });
  }, [send]);

  const refreshModels = useCallback(() => {
    send({ type: "refresh_models" });
  }, [send]);

  const models = useMemo<ModelInfo[]>(
    () => state.providers[state.active.provider] ?? [],
    [state.providers, state.active.provider],
  );

  const pendingApprovals = useMemo(
    () => state.approvals.filter((a) => !a.resolved),
    [state.approvals],
  );

  return {
    ...state,
    models,
    pendingApprovals,
    toast,
    dismissToast: () => setToast(null),
    chat,
    pttStart,
    pttStop,
    toggleContinuous,
    clearJob,
    stop,
    clearDocument,
    approve,
    setModel,
    grantAccess,
    revokeAccess,
    setProject,
    clear,
    refreshModels,
  };
}
