"use client";

import * as React from "react";
import { ApiError, apiFetch, apiUrl, getApiToken, noteAccessLost } from "@/lib/api";

/* The agent's chats (apps/api/routers/agent.py). */

export type Effort = "none" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";
export type Permission = "ask" | "auto";

export interface AgentSession {
  id: string;
  title: string;
  pinned: boolean;
  status: "idle" | "working" | "waiting" | "failed";
  error: string | null;
  plan: PlanStep[];
  permission: Permission;
  picked: string | null;
  effort: Effort | null;
  temporary: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlanStep {
  title: string;
  status: "pending" | "doing" | "done" | "skipped";
}

export interface AgentAbout {
  model:
    | { name: string; mode: string; window: number; sees: boolean; levels: Effort[] }
    | { problem: string };
  skills: { name: string; title: string; use: string }[];
  memory: string[];
  runs_code: boolean;
  limit: number;
  files_at_once: number;
  piece: number;
}

export interface FileRef {
  id: string;
  name: string;
  kind: string;
  size: number;
}

// What a finished step says about itself; each tool has its own fields.
export type Show = Record<string, unknown>;

export type AgentMessage =
  | { id: number; role: "user"; text: string; at: string; files: FileRef[] }
  | {
      id: number;
      role: "assistant";
      text: string;
      at: string;
      thoughts: string;
      calls: { id: string; name: string; label: string }[];
      stopped?: boolean;
      limit?: boolean;
      empty?: boolean;
      cut?: boolean;
    }
  | {
      id: number;
      role: "tool";
      call_id: string;
      name: string;
      at: string;
      show: Show;
      error: string | null;
      stopped: boolean;
    };

export interface Question {
  topic: string;
  question: string;
  options: { label: string; about: string }[];
  several: boolean;
}

export type OpenRequest = { call_id: string } & (
  | { kind: "question"; questions: Question[] }
  | { kind: "approval"; title: string; detail?: string; note?: string; yes?: string; exact?: string; service?: string }
);

export interface SourceRef {
  n: number;
  title?: string;
  url?: string;
  doi?: string;
  year?: number;
  venue?: string;
  authors?: string[] | string;
}

/** A place where the older part of a chat was made into notes for the model. */
export interface Compaction {
  /** The newest message at that moment. */
  at: number;
  time: number;
  before: number;
  after: number;
}

export interface LiveStep {
  id: string;
  name?: string;
  label?: string;
  since?: number;
  line?: string;
  facts?: Show;
}

export type AgentEvent =
  | {
      type: "messages";
      session: AgentSession;
      messages: AgentMessage[];
      hidden: number[];
      /** Of what the page already has, up to `after`, everything behind `kept`
       * was taken out of the chat. */
      after: number;
      kept: number;
      compactions: Compaction[];
      requests: OpenRequest[];
      sources: SourceRef[];
    }
  | { type: "live"; text: string; thoughts: string; steps: LiveStep[]; compacting: boolean }
  | { type: "compacting"; on: boolean }
  | { type: "text"; text: string }
  | { type: "thought"; text: string }
  | ({ type: "step" } & LiveStep)
  | { type: "progress"; id: string; line: string; facts: Show }
  | { type: "gone" };

export interface ContextUse {
  window: number;
  used: number;
  parts: Record<"messages" | "files" | "connectors" | "tools" | "skills" | "system", number>;
}

/** Follows one chat for as long as the page is open, and connects again by
 * itself after a broken connection, from the last message it has. */
export function followChat(
  id: string,
  onEvent: (event: AgentEvent) => void,
  onLink: (up: boolean) => void
): () => void {
  const controller = new AbortController();
  let after = 0;

  async function once() {
    const token = await getApiToken();
    const res = await fetch(apiUrl(`/v1/agent/sessions/${id}/stream?after=${after}`), {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    });
    if (!res.ok || !res.body) {
      noteAccessLost(res.status);
      if (res.status === 404) {
        onEvent({ type: "gone" });
        controller.abort();
      }
      throw new Error(String(res.status));
    }
    onLink(true);
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        if (!frame.startsWith("data: ")) continue;
        const event = JSON.parse(frame.slice(6)) as AgentEvent;
        if (event.type === "messages" && event.messages.length > 0) {
          after = event.messages[event.messages.length - 1].id;
        }
        onEvent(event);
        if (event.type === "gone") controller.abort();
      }
    }
  }

  (async () => {
    let wait = 500;
    while (!controller.signal.aborted) {
      const began = Date.now();
      try {
        await once();
      } catch {
        // Tried again below.
      }
      if (controller.signal.aborted) return;
      onLink(false);
      wait = Date.now() - began > 10_000 ? 500 : Math.min(wait * 2, 10_000);
      await new Promise((r) => setTimeout(r, wait));
    }
  })();

  return () => controller.abort();
}

/** One call with a body that is not JSON. */
async function rawCall(path: string, method: string, body: Blob, signal?: AbortSignal) {
  const token = await getApiToken();
  const res = await fetch(apiUrl(path), {
    method,
    body,
    signal,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/octet-stream" },
  });
  if (!res.ok) {
    noteAccessLost(res.status);
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
    } catch {
      // keep the plain message
    }
    throw new ApiError(res.status, message);
  }
  return res.json();
}

export interface Upload {
  key: string;
  file: File;
  id?: string;
  sent: number;
  state: "sending" | "ready" | "failed";
  error?: string;
  /** For pictures: a small preview from the user's own disk. */
  preview?: string;
}

/** Sends a file in pieces. A broken connection goes on where it stopped. */
export async function uploadFile(
  file: File,
  piece: number,
  signal: AbortSignal,
  onChange: (change: Partial<Upload>) => void
): Promise<void> {
  const made = await apiFetch<{ id: string }>("/v1/agent/files", {
    method: "POST",
    body: JSON.stringify({ name: file.name, size: file.size, type: file.type }),
    signal,
  });
  onChange({ id: made.id });
  let sent = 0;
  let failures = 0;
  while (sent < file.size) {
    try {
      const got = (await rawCall(
        `/v1/agent/files/${made.id}?offset=${sent}`,
        "PUT",
        file.slice(sent, sent + piece),
        signal
      )) as { received: number };
      sent = got.received;
      failures = 0;
      onChange({ sent });
    } catch (e) {
      if (signal.aborted) throw e;
      if (e instanceof ApiError && ![409, 429, 500, 502, 503, 504].includes(e.status)) throw e;
      if (++failures > 6) throw new Error("The connection broke. Remove the file and add it again.");
      await new Promise((r) => setTimeout(r, 600 * 2 ** failures));
      const now = await apiFetch<{ received: number }>(`/v1/agent/files/${made.id}`, { signal }).catch(() => null);
      if (now) sent = now.received;
    }
  }
}

/** For a page that only needs the file's id. */
export async function sendWhole(file: File): Promise<string> {
  let id = "";
  await uploadFile(file, 4 * 1024 * 1024, new AbortController().signal, (now) => {
    if (now.id) id = now.id;
  });
  return id;
}

export async function speechToText(sound: Blob): Promise<string> {
  return ((await rawCall("/v1/agent/speech", "POST", sound)) as { text: string }).text;
}

export async function fetchFile(path: string): Promise<Blob> {
  const token = await getApiToken();
  const res = await fetch(apiUrl(path), { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) {
    noteAccessLost(res.status);
    throw new ApiError(res.status, "This file could not be opened.");
  }
  return res.blob();
}

export async function saveFile(path: string, name: string): Promise<void> {
  const url = URL.createObjectURL(await fetchFile(path));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export const workPath = (session: string, path: string) =>
  `/v1/agent/sessions/${session}/work/${path.split("/").map(encodeURIComponent).join("/")}`;

// Pictures need the sign-in with the request, so they come as blobs. Kept, so
// that scrolling and new messages do not fetch them again.
const kept = new Map<string, Promise<string>>();

/** A picture from the API as an address an <img> can use. */
export function usePicture(path: string | null, version = ""): { url?: string; failed: boolean } {
  const [state, setState] = React.useState<{ url?: string; failed: boolean }>({ failed: false });
  React.useEffect(() => {
    if (!path) return;
    let gone = false;
    const key = `${path}#${version}`;
    let made = kept.get(key);
    if (!made) {
      made = fetchFile(path).then((b) => URL.createObjectURL(b));
      kept.set(key, made);
      made.catch(() => kept.delete(key));
      if (kept.size > 80) {
        const [oldest, address] = kept.entries().next().value!;
        kept.delete(oldest);
        address.then((u) => setTimeout(() => URL.revokeObjectURL(u), 60_000)).catch(() => undefined);
      }
    }
    setState({ failed: false });
    made.then(
      (url) => !gone && setState({ url, failed: false }),
      () => !gone && setState({ failed: true })
    );
    return () => {
      gone = true;
    };
  }, [path, version]);
  return state;
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

export function formatTokens(n: number): string {
  if (n < 1000) return String(n);
  if (n < 999_950) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

export function formatTime(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

/** "3 minutes ago", with the exact time for whoever wants it. */
export function useAgo(at: string): { ago: string; exact: string } {
  const [now, setNow] = React.useState(() => Date.now());
  React.useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);
  const then = new Date(at);
  // The clocks of the server and of this device differ a little.
  const minutes = Math.floor(Math.max(0, Math.max(now, Date.now()) - then.getTime()) / 60_000);
  const time = then.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const day = then.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"} ago`;
  return {
    ago:
      minutes < 1 ? "Just now"
        : minutes < 60 ? count(minutes, "minute")
          : minutes < 1440 ? count(Math.floor(minutes / 60), "hour")
            : minutes < 10_080 ? count(Math.floor(minutes / 1440), "day")
              : day,
    exact: `${day}, ${time}`,
  };
}

/** Ticks once a second while something runs. */
export function useNow(on: boolean): number {
  const [now, setNow] = React.useState(() => Date.now());
  React.useEffect(() => {
    if (!on) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [on]);
  return now;
}
