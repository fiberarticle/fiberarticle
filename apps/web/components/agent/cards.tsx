"use client";

import * as React from "react";
import { Check, ChevronRight } from "lucide-react";
import { ServiceLogo } from "@/components/agent/connectors";
import { Fold } from "@/components/agent/trail";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { Button } from "@/components/ui/button";
import type { OpenRequest, PlanStep, Question } from "@/lib/agent";
import { cn } from "@/lib/utils";

type Given = { picked: string[]; text: string };

/** The agent's questions, one tab each, with the user's own words as the last
 * choice. Works with the keyboard: numbers, arrows, Enter, Escape. */
export function Questions({
  questions,
  onAnswer,
  onSkip,
  onWrite,
}: {
  questions: Question[];
  onAnswer: (answers: Given[]) => Promise<void>;
  onSkip: () => Promise<void>;
  /** The user would rather talk about it. */
  onWrite: () => void;
}) {
  const [at, setAt] = React.useState(0);
  const [given, setGiven] = React.useState<Given[]>(() => questions.map(() => ({ picked: [], text: "" })));
  const [busy, setBusy] = React.useState<"send" | "skip" | null>(null);
  const root = React.useRef<HTMLDivElement>(null);
  const one = questions.length === 1;
  const review = at === questions.length;
  const question = questions[at];
  const ready = (g: Given) => g.picked.length > 0 || g.text.trim() !== "";

  React.useEffect(() => {
    root.current?.querySelector<HTMLElement>("[data-first]")?.focus({ preventScroll: true });
  }, [at]);

  async function send(answers: Given[]) {
    setBusy("send");
    await onAnswer(answers.map((g) => ({ picked: g.picked, text: g.text.trim() })));
    setBusy(null);
  }

  function next(answers: Given[]) {
    if (one) void send(answers);
    else setAt(Math.min(at + 1, questions.length));
  }

  function pick(label: string) {
    const now = given[at];
    const picked = question.several
      ? now.picked.includes(label)
        ? now.picked.filter((p) => p !== label)
        : [...now.picked, label]
      : [label];
    const all = given.map((g, i) => (i === at ? { picked, text: question.several ? g.text : "" } : g));
    setGiven(all);
    if (!question.several) next(all);
  }

  function write(text: string) {
    setGiven(given.map((g, i) => (i === at ? { picked: question.several ? g.picked : [], text } : g)));
  }

  function onKeyDown(e: React.KeyboardEvent) {
    const typing = (e.target as HTMLElement).tagName === "INPUT";
    if (e.key === "Escape") return onWrite();
    if (typing || review) return;
    const n = Number(e.key);
    if (n >= 1 && n <= question.options.length) {
      e.preventDefault();
      pick(question.options[n - 1].label);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const rows = [...(root.current?.querySelectorAll<HTMLElement>("[data-row]") ?? [])];
      const here = rows.indexOf(document.activeElement as HTMLElement);
      rows[(here + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length]?.focus();
    } else if (!one && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
      setAt(Math.min(Math.max(at + (e.key === "ArrowRight" ? 1 : -1), 0), questions.length));
    }
  }

  return (
    <div ref={root} onKeyDown={onKeyDown} className="ag-in rounded-2xl border border-border bg-card" role="group" aria-label="Questions for you">
      {!one && (
        <div className="flex gap-1 overflow-x-auto border-b border-border p-2" role="tablist">
          {questions.map((q, i) => (
            <button
              key={i}
              type="button"
              role="tab"
              aria-selected={i === at}
              onClick={() => setAt(i)}
              className={cn(
                "flex shrink-0 cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm transition-colors",
                i === at ? "bg-accent font-medium" : "text-muted-foreground hover:text-foreground"
              )}
            >
              <Tick on={ready(given[i])} />
              {q.topic}
            </button>
          ))}
          <button
            type="button"
            role="tab"
            aria-selected={review}
            onClick={() => setAt(questions.length)}
            className={cn(
              "shrink-0 cursor-pointer rounded-lg px-2.5 py-1.5 text-sm transition-colors",
              review ? "bg-accent font-medium" : "text-muted-foreground hover:text-foreground"
            )}
          >
            Submit
          </button>
        </div>
      )}

      <div className="max-h-[46svh] overflow-y-auto p-3 sm:p-4">
        {review ? (
          <div className="flex flex-col gap-3">
            <p className="font-semibold">Your answers</p>
            <dl className="flex flex-col gap-2 text-sm">
              {questions.map((q, i) => (
                <div key={i} className="min-w-0">
                  <dt className="break-words text-muted-foreground">{q.question}</dt>
                  <dd className="break-words font-medium">
                    {[...given[i].picked, given[i].text.trim()].filter(Boolean).join(", ") || "Not answered, the agent decides"}
                  </dd>
                </div>
              ))}
            </dl>
            <Button data-first className="self-start" loading={busy === "send"} onClick={() => send(given)}>
              Submit answers
            </Button>
          </div>
        ) : (
          <>
            <p className="break-words px-1 pb-2 font-semibold">{question.question}</p>
            <div className="flex flex-col">
              {question.options.map((option, i) => {
                const on = given[at].picked.includes(option.label);
                return (
                  <button
                    key={option.label}
                    type="button"
                    data-row
                    data-first={i === 0 ? "" : undefined}
                    disabled={busy !== null}
                    aria-pressed={on}
                    onClick={() => pick(option.label)}
                    className={cn(
                      "flex w-full cursor-pointer gap-3 rounded-xl px-2 py-2 text-left outline-none transition-colors hover:bg-accent focus-visible:bg-accent",
                      on && "bg-accent"
                    )}
                  >
                    <span className="flex h-6 w-5 shrink-0 items-center justify-center text-sm tabular-nums text-muted-foreground">
                      {question.several ? <Tick on={on} /> : i + 1}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block break-words leading-6">
                        {option.label}
                        {i === 0 && !question.several && <span className="text-sm text-muted-foreground"> (recommended)</span>}
                      </span>
                      {option.about && (
                        <span className="block break-words text-sm leading-5 text-muted-foreground">{option.about}</span>
                      )}
                    </span>
                    {on && !question.several && <Check className="mt-1 size-4 shrink-0" />}
                  </button>
                );
              })}
              <div className="flex items-center gap-3 rounded-xl px-2 py-1.5 focus-within:bg-accent">
                <span className="flex w-5 shrink-0 justify-center text-sm tabular-nums text-muted-foreground">
                  {question.options.length + 1}
                </span>
                <input
                  data-row
                  value={given[at].text}
                  maxLength={2000}
                  onChange={(e) => write(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && ready(given[at])) {
                      e.preventDefault();
                      next(given);
                    }
                  }}
                  placeholder="Type your own answer"
                  aria-label="Your own answer"
                  className="h-8 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
                />
              </div>
            </div>
            {(question.several || given[at].text.trim() !== "") && (
              <Button
                size="sm"
                className="mt-2"
                loading={busy === "send"}
                disabled={!ready(given[at])}
                onClick={() => next(given)}
              >
                {one ? "Send answer" : "Next"}
              </Button>
            )}
          </>
        )}
      </div>

      <div className="flex flex-wrap gap-x-1 border-t border-border p-2 text-sm">
        <button type="button" onClick={onWrite} className="cursor-pointer rounded-lg px-2.5 py-1.5 text-muted-foreground hover:bg-accent hover:text-foreground">
          Chat about this
        </button>
        <button
          type="button"
          disabled={busy !== null}
          onClick={async () => {
            setBusy("skip");
            await onSkip();
            setBusy(null);
          }}
          className="inline-flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          {busy === "skip" && <MatrixLoader variant="orbit" />} Skip, you decide
        </button>
      </div>
    </div>
  );
}

/** A box whose tick draws itself. */
function Tick({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        "flex size-4 shrink-0 items-center justify-center rounded-[5px] border transition-colors duration-200",
        on ? "border-foreground bg-foreground text-background" : "border-muted-foreground/60"
      )}
    >
      <svg viewBox="0 0 16 16" className="size-3" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
        <path d="M3.5 8.5 6.5 11.5 12.5 4.8" className="ag-tick" data-on={on} pathLength={1} />
      </svg>
    </span>
  );
}

export function Approval({
  request,
  onAnswer,
}: {
  request: Extract<OpenRequest, { kind: "approval" }>;
  onAnswer: (allow: boolean) => Promise<void>;
}) {
  const [busy, setBusy] = React.useState<"yes" | "no" | null>(null);
  async function answer(allow: boolean) {
    setBusy(allow ? "yes" : "no");
    await onAnswer(allow);
    setBusy(null);
  }
  return (
    <div className="ag-in rounded-2xl border border-border bg-card p-4" role="group" aria-label={request.title}>
      <p className="flex items-center gap-2.5 font-semibold">
        {request.service && <ServiceLogo name={request.service} size={28} />}
        <span className="min-w-0 break-words">{request.title}</span>
      </p>
      {request.detail && <p className="mt-1 line-clamp-6 break-words text-sm">{request.detail}</p>}
      {request.note && <p className="mt-1 break-words text-sm text-muted-foreground">{request.note}</p>}
      {request.exact && (
        <pre className="mt-2.5 max-h-52 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-background p-3 font-sans text-sm leading-6 [overflow-wrap:anywhere]">
          {request.exact}
        </pre>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" loading={busy === "yes"} disabled={busy !== null} onClick={() => answer(true)}>
          {request.yes ?? "Allow"}
        </Button>
        <Button size="sm" variant="outline" loading={busy === "no"} disabled={busy !== null} onClick={() => answer(false)}>
          Not now
        </Button>
      </div>
    </div>
  );
}

/** The agent's to-do list, one line until it is opened. */
export function Plan({ steps, working }: { steps: PlanStep[]; working: boolean }) {
  const [open, setOpen] = React.useState(false);
  const done = steps.filter((s) => s.status === "done" || s.status === "skipped").length;
  const now = steps.find((s) => s.status === "doing") ?? steps.find((s) => s.status === "pending");
  if (!steps.length || !now) return null;
  return (
    <div className="ag-in rounded-2xl border border-border bg-card">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full cursor-pointer flex-col gap-2 px-3.5 py-2.5 text-left"
      >
        <span className="flex w-full items-center gap-2 text-sm">
          <span className="min-w-0 flex-1 truncate font-medium">{now.title}</span>
          <span className="shrink-0 tabular-nums text-muted-foreground">
            {done} of {steps.length}
          </span>
          <ChevronRight className={cn("size-4 shrink-0 text-muted-foreground transition-transform duration-200", open ? "-rotate-90" : "rotate-90")} />
        </span>
        <span className="flex w-full gap-1" aria-hidden>
          {steps.map((s, i) => (
            <span key={i} className="h-1 flex-1 overflow-hidden rounded-full bg-muted-foreground/20">
              <span
                className={cn(
                  "block h-full rounded-full bg-primary transition-[width] duration-500",
                  s.status === "done" || s.status === "skipped" ? "w-full" : s.status === "doing" ? "w-1/2" : "w-0"
                )}
              />
            </span>
          ))}
        </span>
      </button>
      <Fold open={open}>
        <ul className="flex max-h-[34svh] flex-col gap-2 overflow-y-auto px-3.5 pb-3 pt-1 text-sm">
          {steps.map((s, i) => (
            <li key={i} className="flex gap-2.5">
              <span className="flex h-5 shrink-0 items-center">
                {s.status === "doing" && working ? (
                  <span className="flex size-4 items-center justify-center"><MatrixLoader size="sm" variant="twinkle" /></span>
                ) : (
                  <Tick on={s.status === "done"} />
                )}
              </span>
              <span className={cn("min-w-0 break-words", s.status !== "doing" && "text-muted-foreground", s.status === "skipped" && "line-through")}>
                {s.title}
              </span>
            </li>
          ))}
        </ul>
      </Fold>
    </div>
  );
}
