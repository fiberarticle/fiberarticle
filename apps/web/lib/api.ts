"use client";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:5000";

let cachedToken: string | null = null;
let cachedExpiry = 0;

function decodeJwtExpiry(token: string): number {
  try {
    const payload = token.split(".")[1];
    const json = JSON.parse(
      atob(payload.replace(/-/g, "+").replace(/_/g, "/"))
    );
    return typeof json.exp === "number" ? json.exp * 1000 : 0;
  } catch {
    return 0;
  }
}

/** Asks for a token, and again after a moment when the server is busy. */
async function askForToken(): Promise<string> {
  for (let turn = 1; ; turn++) {
    const res = await fetch("/api/auth/token", { credentials: "include" });
    if (res.ok) {
      const data = (await res.json()) as { token: string };
      cachedToken = data.token;
      cachedExpiry = decodeJwtExpiry(data.token);
      return data.token;
    }
    if (res.status === 401) {
      throw new ApiError(401, "Your sign-in has ended. Please sign in again.");
    }
    if (turn === 4) {
      throw new ApiError(res.status, "Fiberarticle is very busy right now. Please try again in a minute.");
    }
    // Not all at the same moment: a whole class may be waiting.
    await new Promise((done) => setTimeout(done, turn * 1000 + Math.random() * 1500));
  }
}

let asking: Promise<string> | null = null;

export async function getApiToken(): Promise<string> {
  if (cachedToken && Date.now() < cachedExpiry - 30_000) {
    return cachedToken;
  }
  // A page starts with several calls at once. They share one question.
  asking ??= askForToken().finally(() => {
    asking = null;
  });
  return asking;
}

/**
 * Fired on window when the API answers 402: the account no longer has full
 * access (an admin removed it, or the payment was refunded). The app layout
 * listens for it (components/access-watcher.tsx) and brings up the unlock
 * page.
 */
export const ACCESS_LOST_EVENT = "fa:access-lost";

/** Announces a 402 answer; see ACCESS_LOST_EVENT. For callers that use
 * fetch directly instead of apiFetch (uploads, streams). */
export function noteAccessLost(status: number): void {
  if (status === 402 && typeof window !== "undefined") {
    window.dispatchEvent(new Event(ACCESS_LOST_EVENT));
  }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T>(
  path: string,
  init?: RequestInit
): Promise<T> {
  const token = await getApiToken();
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
      Authorization: `Bearer ${token}`,
    },
  });
  if (!res.ok) {
    noteAccessLost(res.status);
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // keep default message
    }
    throw new ApiError(res.status, message);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export function apiUrl(path: string): string {
  return `${API_URL}${path}`;
}
