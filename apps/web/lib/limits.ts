import { APIError, createAuthMiddleware, getIp } from "better-auth/api";

/*
 * How often sign-in, sign-up, and the mails around them may be tried.
 *
 * Better Auth counts per internet address only, and allows three tries. A
 * college shares one address, so the fourth student of a class was refused.
 * Here the strict numbers belong to the account or the mail address somebody
 * is trying, and the numbers for a whole address have room for a class.
 */

type Rule = { most: number; seconds: number };

const MINUTE = 60;
const HOUR = 3600;

/** Times of the last events, by who they belong to. Lives in this process:
 * there is one, and a restart may forget. */
export class Counter {
  private times = new Map<string, number[]>();

  constructor(private remember = 20_000) {}

  /** Seconds to wait, or 0 when there is room under every rule. */
  wait(who: string, rules: Rule[], now = Date.now()): number {
    const times = this.times.get(who);
    if (!times) return 0;
    let wait = 0;
    for (const { most, seconds } of rules) {
      if (times.length < most) continue;
      // The oldest of the last `most` events must be out of the window.
      const free = times[times.length - most] + seconds * 1000;
      if (free > now) wait = Math.max(wait, Math.ceil((free - now) / 1000));
    }
    return wait;
  }

  add(who: string, rules: Rule[], now = Date.now()): void {
    const keep = Math.max(...rules.map((r) => r.most));
    const longest = Math.max(...rules.map((r) => r.seconds)) * 1000;
    const times = (this.times.get(who) ?? []).filter((t) => now - t < longest);
    times.push(now);
    // Moved to the end: the ones not seen for longest are forgotten first.
    this.times.delete(who);
    this.times.set(who, times.slice(-keep));
    if (this.times.size > this.remember) {
      this.times.delete(this.times.keys().next().value as string);
    }
  }
}

interface Limits {
  /** All tries of one internet address. */
  address: Rule[];
  /** Tries that were refused, of one internet address. */
  wrong?: Rule[];
  /** Tries for one mail address, from one internet address. */
  account?: Rule[];
  /** Tries for one mail address, wherever they come from. For what sends a
   * mail: nobody's inbox can be filled. */
  mailbox?: Rule[];
}

const LIMITS: Record<string, Limits> = {
  "/sign-in/email": {
    address: [{ most: 150, seconds: MINUTE }],
    wrong: [{ most: 40, seconds: 2 * MINUTE }],
    account: [{ most: 6, seconds: MINUTE }, { most: 40, seconds: HOUR }],
  },
  "/sign-in/social": { address: [{ most: 150, seconds: MINUTE }] },
  "/sign-up/email": {
    address: [{ most: 200, seconds: 10 * MINUTE }],
    account: [{ most: 5, seconds: MINUTE }],
  },
  "/email-otp/send-verification-otp": {
    address: [{ most: 150, seconds: 10 * MINUTE }],
    mailbox: [{ most: 3, seconds: MINUTE }, { most: 10, seconds: HOUR }],
  },
  // One code also dies after three wrong tries, whoever makes them.
  "/email-otp/verify-email": {
    address: [{ most: 200, seconds: 10 * MINUTE }],
    wrong: [{ most: 40, seconds: 2 * MINUTE }],
    account: [{ most: 6, seconds: MINUTE }],
  },
  "/request-password-reset": {
    address: [{ most: 100, seconds: 10 * MINUTE }],
    mailbox: [{ most: 3, seconds: MINUTE }, { most: 10, seconds: HOUR }],
  },
};

/** For Better Auth's own `rateLimit`. The paths above are counted here
 * instead; the rest keeps its rule per address, with room for a class. */
export const RATE_LIMIT = {
  window: 10,
  max: 1000,
  customRules: Object.fromEntries(
    Object.keys(LIMITS).map((path) => [path, false as const])
  ),
};

const counter = new Counter();

type Context = Parameters<Parameters<typeof createAuthMiddleware>[0]>[0];

function about(ctx: Context) {
  const limits = LIMITS[ctx.path];
  // Without a request it is our own code asking, not a visitor.
  if (!limits || !ctx.request || process.env.NODE_ENV !== "production") return null;
  const address = getIp(ctx.request, ctx.context.options) ?? "unknown";
  const typed = (ctx.body as { email?: unknown } | undefined)?.email;
  const email = typeof typed === "string" ? typed.trim().toLowerCase().slice(0, 254) : "";
  const all: [string, Rule[]][] = [[`${ctx.path}|${address}`, limits.address]];
  if (email && limits.account) all.push([`${ctx.path}|${address}|${email}`, limits.account]);
  if (email && limits.mailbox) all.push([`${ctx.path}|mailbox|${email}`, limits.mailbox]);
  const wrong: [string, Rule[]] | null = limits.wrong
    ? [`${ctx.path}|${address}|wrong`, limits.wrong]
    : null;
  return { all, wrong };
}

/** Refuses the request when it is one too many. In the `before` hook. */
export function countTry(ctx: Context): void {
  const found = about(ctx);
  if (!found) return;
  const { all, wrong } = found;
  const wait = Math.max(
    ...[...all, ...(wrong ? [wrong] : [])].map(([who, rules]) => counter.wait(who, rules))
  );
  if (wait > 0) {
    const time = wait > 90 ? `${Math.ceil(wait / 60)} minutes` : `${wait} seconds`;
    throw new APIError(
      "TOO_MANY_REQUESTS",
      { message: `Too many tries. Please wait ${time} and try again.` },
      { "Retry-After": String(wait) }
    );
  }
  for (const [who, rules] of all) counter.add(who, rules);
}

/** Remembers a try that was refused. In the `after` hook. */
export function countWrong(ctx: Context): void {
  const returned = ctx.context.returned;
  if (!(returned instanceof APIError) || returned.statusCode === 429) return;
  const wrong = about(ctx)?.wrong;
  if (wrong) counter.add(...wrong);
}
