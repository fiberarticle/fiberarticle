import type { AgentMessage, LiveStep, Show } from "@/lib/agent";

type User = Extract<AgentMessage, { role: "user" }>;
type Reply = Extract<AgentMessage, { role: "assistant" }>;
export type Done = Extract<AgentMessage, { role: "tool" }>;

export type Item =
  | { kind: "thought"; key: string; text: string }
  | { kind: "words"; key: string; text: string }
  | { kind: "step"; key: string; name: string; label: string; done?: Done; live?: LiveStep };

/** What one message of the user led to. */
export interface Turn {
  key: string;
  user?: User;
  items: Item[];
  final?: Reply;
  /** Everything it answered. Reminded to finish something, it answers again. */
  answer: string;
  end?: string;
  /** The agent has not come to this message yet. */
  queued: boolean;
  /** This is where the agent works right now. */
  live: boolean;
}

/** How many of the last steps only showed something finished. */
function showing(items: Item[]): number {
  let n = 0;
  while (n < items.length) {
    const item = items[items.length - 1 - n];
    if (item.kind !== "step" || !["show_result", "give_download"].includes(item.name)) break;
    n += 1;
  }
  return n;
}

export function toTurns(messages: AgentMessage[], steps: LiveStep[], working: boolean): Turn[] {
  const results = new Map<string, Done>();
  for (const m of messages) if (m.role === "tool") results.set(m.call_id, m);
  const running = new Map(steps.map((s) => [s.id, s]));

  const turns: Turn[] = [];
  for (const m of messages) {
    if (m.role === "user" || turns.length === 0) {
      turns.push({
        key: String(m.id),
        user: m.role === "user" ? m : undefined,
        items: [],
        answer: "",
        queued: false,
        live: false,
      });
      if (m.role === "user") continue;
    }
    if (m.role !== "assistant") continue;
    const turn = turns[turns.length - 1];
    const before = turn.final;
    turn.final = undefined;
    if (m.thoughts) turn.items.push({ kind: "thought", key: `t${m.id}`, text: m.thoughts });
    if (m.calls.length === 0) {
      turn.final = m;
      const said = turn.items[turn.items.length - 1 - showing(turn.items)];
      if (!m.text && !turn.answer && said?.kind === "words") {
        // It answered while it showed the result, and had nothing to add.
        turn.answer = said.text;
        turn.items = turn.items.filter((i) => i !== said);
      }
      turn.answer = [turn.answer, m.text].filter(Boolean).join(before?.cut ? "" : "\n\n");
      turn.end = m.at;
      continue;
    }
    if (m.text) turn.items.push({ kind: "words", key: `w${m.id}`, text: m.text });
    for (const call of m.calls) {
      const done = results.get(call.id);
      turn.items.push({
        kind: "step", key: call.id, name: call.name, label: call.label, done, live: running.get(call.id),
      });
      turn.end = done?.at ?? m.at;
    }
  }

  const last = turns.length - 1;
  if (working && last >= 0) {
    let at = last;
    while (at > 0 && turns[at].items.length === 0 && !turns[at].final && !turns[at - 1].final) {
      turns[at].queued = true;
      at -= 1;
    }
    turns[at].live = true;
  }
  return turns;
}

/** Finished work the user can open, newest version of each only. */
export function resultsOf(turn: Turn): { key: string; show: Show; at: number }[] {
  const found = new Map<string, { key: string; show: Show; at: number }>();
  for (const item of turn.items) {
    if (item.kind !== "step" || !item.done || item.done.error) continue;
    const show = item.done.show;
    const key = show.result
      ? `r:${show.result}`
      : show.download
        ? `d:${show.download}`
        : show.venues
          ? `v:${item.key}`
          : show.document_id && item.name !== "read_article"
            ? `a:${show.document_id}`
            : show.table_id
              ? `t:${show.table_id}`
              : show.run_id && !show.early && item.name === "wait_for_research"
                ? `s:${show.run_id}`
                : null;
    if (!key) continue;
    found.delete(key);
    found.set(key, { key, show, at: item.done.id });
  }
  return [...found.values()];
}

const PAST: Record<string, string> = {
  Writing: "Wrote", Changing: "Edited", Reading: "Read", Searching: "Searched", Looking: "Looked", Checking: "Checked",
  Showing: "Showed", Adding: "Added", Opening: "Opened", Matching: "Matched", Planning: "Made a plan",
  Updating: "Updated", Using: "Used", Asking: "Asked", Remembering: "Remembered", Starting: "Started",
  Researching: "Finished the research", Filling: "Filled", Undoing: "Undid", Setting: "Set", Preparing: "Prepared",
};

export function titleOf(name: string, label: string, done: Done | undefined): string {
  if (!done) return label;
  if (name === "write_file" && done.show.path) return `Created ${done.show.path}`;
  if (name === "read_file" && done.show.name) return `Read ${done.show.name}`;
  if (name === "use_helpers" || / helpers? working$/.test(label)) return label.replace("working", "finished");
  if (done.stopped) return label;
  const [first, ...rest] = label.split(" ");
  return PAST[first] ? [PAST[first], ...rest].join(" ") : label;
}
