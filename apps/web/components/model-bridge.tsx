"use client";

import * as React from "react";
import { apiFetch, apiUrl, getApiToken } from "@/lib/api";
import type { LlmConfig } from "@/lib/types";

/* A model on the user's own computer (Ollama, LM Studio and others) cannot be
 * reached by our server. This tab can reach it, so it carries the questions
 * there and the answers back (apps/api/llm/bridge.py). One tab does it at a
 * time; when that one is closed, the next takes over. */

export const MODEL_CHANGED = "fa:model-changed";

/** Whether an address means the computer the user sits at. */
export function onThisComputer(url: string | null | undefined): boolean {
  try {
    const host = new URL(url ?? "").hostname.toLowerCase();
    return host === "localhost" || host.endsWith(".localhost") || host === "[::1]" || /^127\.\d+\.\d+\.\d+$/.test(host);
  } catch {
    return false;
  }
}

const NOT_ANSWERING = (base: string) =>
  `The model at ${base} does not answer. Start it on this computer, and check that it allows ${window.location.origin} (Settings, AI Model shows how).`;

interface Ask {
  id: string;
  method?: string;
  url?: string;
  body?: string;
  cancel?: boolean;
}

/** Chrome asks the user once before a website may reach this computer. */
export function askLocalModel(url: string, init: RequestInit): Promise<Response> {
  return fetch(url, { ...init, credentials: "omit", targetAddressSpace: "loopback" } as RequestInit);
}

async function send(id: string, what: string, body: BodyInit, type: string): Promise<boolean> {
  for (let attempt = 0; attempt < 4; attempt++) {
    try {
      const res = await fetch(apiUrl(`/v1/bridge/${id}/${what}`), {
        method: "POST",
        body,
        headers: { Authorization: `Bearer ${await getApiToken()}`, "Content-Type": type },
      });
      if (res.ok) return true;
      if (res.status < 500) return false;
    } catch {
      // A short break in the connection.
    }
    await new Promise((r) => setTimeout(r, 400 * 2 ** attempt));
  }
  return false;
}

async function carry(ask: Ask, base: string, stop: AbortController): Promise<void> {
  const json = "application/json";
  const home = new URL(base);
  const target = new URL(ask.url ?? "");
  // Only ever the address this user saved.
  if (target.origin !== home.origin || !onThisComputer(ask.url)) {
    await send(ask.id, "error", JSON.stringify({ error: "This address was not saved in Settings." }), json);
    return;
  }
  let started = false;
  const alive = () =>
    send(ask.id, "still", "", json).then((wanted) => {
      if (!wanted) stop.abort();
    });
  void alive();
  const pulse = setInterval(alive, 20_000);
  try {
    const res = await askLocalModel(target.href, {
      method: ask.method,
      signal: stop.signal,
      ...(ask.body ? { body: ask.body, headers: { "Content-Type": json } } : {}),
    });
    started = true;
    const head = { status: Math.max(200, res.status), type: res.headers.get("content-type") ?? "" };
    if (!(await send(ask.id, "head", JSON.stringify(head), json))) return stop.abort();
    const reader = res.body?.getReader();
    // While one piece is on its way the next ones gather, so a fast model does
    // not cause a request for every word.
    let waiting: Uint8Array[] = [];
    let over = false;
    let wake = () => {};
    const read = (async () => {
      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;
        waiting.push(value);
        wake();
      }
    })().finally(() => {
      over = true;
      wake();
    });
    for (;;) {
      if (waiting.length === 0) {
        if (over) break;
        await new Promise<void>((r) => {
          wake = r;
          if (waiting.length || over) r();
        });
        continue;
      }
      const piece = new Blob(waiting as BlobPart[]);
      waiting = [];
      if (!(await send(ask.id, "data", piece, "application/octet-stream"))) {
        stop.abort();
        return;
      }
    }
    await read;
    await send(ask.id, "end", "", json);
  } catch {
    if (stop.signal.aborted) return;
    const error = started ? "The model stopped in the middle of its answer." : NOT_ANSWERING(home.origin);
    await send(ask.id, "error", JSON.stringify({ error }), json);
  } finally {
    clearInterval(pulse);
  }
}

/** Tells the server which connection is this browser's newest one. */
function browserName(): string {
  const key = "fa:browser";
  try {
    const kept = localStorage.getItem(key) ?? crypto.randomUUID();
    localStorage.setItem(key, kept);
    return kept;
  } catch {
    return "";
  }
}

async function serve(base: string, signal: AbortSignal): Promise<void> {
  const running = new Map<string, AbortController>();
  signal.addEventListener("abort", () => running.forEach((c) => c.abort()));
  let wait = 500;
  while (!signal.aborted) {
    try {
      const res = await fetch(apiUrl(`/v1/bridge?browser=${browserName()}`), {
        headers: { Authorization: `Bearer ${await getApiToken()}` },
        signal,
      });
      if (!res.ok || !res.body) throw new Error(String(res.status));
      wait = 500;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          if (!frame.startsWith("data: ")) continue;
          const ask = JSON.parse(frame.slice(6)) as Ask;
          if (ask.cancel) {
            running.get(ask.id)?.abort();
            continue;
          }
          const stop = new AbortController();
          running.set(ask.id, stop);
          void carry(ask, base, stop).finally(() => running.delete(ask.id));
        }
      }
    } catch {
      if (signal.aborted) return;
    }
    wait = Math.min(wait * 2, 15_000);
    await new Promise((r) => setTimeout(r, wait));
  }
}

export function ModelBridge() {
  React.useEffect(() => {
    let stop = new AbortController();
    async function begin() {
      stop.abort();
      const mine = (stop = new AbortController());
      try {
        const config = await apiFetch<LlmConfig>("/v1/me/llm-config");
        if (mine.signal.aborted || config.mode !== "local" || !onThisComputer(config.base_url)) return;
        const work = () => serve(config.base_url!, mine.signal);
        // The lock also keeps the browser from putting this tab to sleep.
        if (navigator.locks) await navigator.locks.request("fa-model-bridge", { signal: mine.signal }, work);
        else await work();
      } catch {
        // Closed, changed, or signed out.
      }
    }
    void begin();
    window.addEventListener(MODEL_CHANGED, begin);
    return () => {
      window.removeEventListener(MODEL_CHANGED, begin);
      stop.abort();
    };
  }, []);
  return null;
}
