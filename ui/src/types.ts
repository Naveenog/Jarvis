export type AppState = "idle" | "listening" | "thinking" | "speaking";

export type ModelInfo = {
  id: string;
  name: string;
  provider: string;
  params?: string | null;
  size?: number | null;
};

export type Providers = Record<string, ModelInfo[]>;

export type ToolRun = {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  result?: string;
  ok?: boolean;
};

export type AccessGrant = {
  id: number;
  path: string;
  display: string;
  mode: "read" | "write";
  is_dir: boolean;
  source: string;
  created_at: number;
};

export type FileEvent = {
  id: string;
  action: "read" | "write" | "edit" | string;
  path: string;
  display: string;
  summary?: string;
  diff?: string | null;
  ok?: boolean;
  at: number;
};

export type Approval = {
  id: string;
  tool: string;
  arguments: Record<string, unknown>;
  preview: string;
  risk: string;
  resolved?: "approved" | "denied";
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  streaming?: boolean;
  language?: string;
  voice?: boolean;
  tools?: ToolRun[];
  approvals?: Approval[];
};

export type Toast = {
  id: number;
  kind: "info" | "error";
  text: string;
};

export type TaskInfo = {
  text: string;
  kind: "chat" | "document" | "tool" | string;
};

export type JobInfo = {
  id: string;
  kind: string;
  title: string;
  detail: string;
  status: "running" | "playing" | "paused" | "done" | "error" | "stopped" | string;
  progress?: number | null;
  started_at?: number;
  finished_at?: number | null;
};

export type DocumentSession = {
  id: string;
  path: string;
  display: string;
  title: string;
  format: string;
  finalPath?: string;
  finalDisplay?: string;
  content: string;
  streaming: boolean;
  done: boolean;
  exported?: boolean;
  note?: string;
  error?: string | null;
};
