"use client";

import * as React from "react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Loading } from "@/components/ui/matrix-loader";
import { apiFetch } from "@/lib/api";
import { formatTokens, type ContextUse, type Effort } from "@/lib/agent";
import { cn } from "@/lib/utils";

export const EFFORTS: Record<Effort, string> = {
  none: "Off", minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max",
};

const toolButton =
  "inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full px-2.5 text-sm text-muted-foreground outline-none transition-colors hover:bg-accent hover:text-foreground focus-visible:bg-accent data-[state=open]:bg-accent data-[state=open]:text-foreground";

/** How long the model thinks. Only the levels this model really has. */
export function EffortPicker({
  levels,
  value,
  onChange,
}: {
  levels: Effort[];
  value: Effort | null;
  onChange: (value: Effort | null) => void;
}) {
  // Remembered, so that Manual comes back to where it was.
  const [kept, setKept] = React.useState<Effort>(value ?? (levels.includes("high") ? "high" : levels[levels.length - 1]));
  if (levels.length < 2) return null;
  const now = value && levels.includes(value) ? value : null;
  const at = Math.max(0, levels.indexOf(now ?? kept));
  function set(level: Effort) {
    setKept(level);
    onChange(level);
  }
  // The knob is as wide as the space it needs at both ends.
  const spot = (i: number) => `calc(18px + (100% - 36px) * ${i / (levels.length - 1)})`;
  return (
    <Popover>
      <PopoverTrigger className={toolButton} aria-label={`Effort: ${now ? EFFORTS[now] : "Auto"}`}>
        <span className="max-sm:hidden">Effort</span>
        <span className="text-foreground">{now ? EFFORTS[now] : "Auto"}</span>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" className="w-[min(21rem,calc(100vw-1.5rem))] p-3.5" collisionPadding={12}>
        <div className="flex items-center justify-between gap-3">
          <p className="text-[15px]">
            <span className="text-muted-foreground">Effort</span>{" "}
            <span className="font-medium">{now ? EFFORTS[now] : "Auto"}</span>
          </p>
          <div className="flex rounded-lg bg-muted p-0.5 text-sm" role="radiogroup" aria-label="Who decides the effort">
            {(["Auto", "Manual"] as const).map((name) => {
              const on = (name === "Manual") === (now !== null);
              return (
                <button
                  key={name}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => (name === "Auto" ? onChange(null) : set(levels[at]))}
                  className={cn(
                    "cursor-pointer rounded-md px-2.5 py-1 transition-colors",
                    on ? "bg-popover font-medium shadow-sm" : "text-muted-foreground"
                  )}
                >
                  {name}
                </button>
              );
            })}
          </div>
        </div>
        <div className={cn("relative mt-3.5 h-9 transition-opacity", now === null && "opacity-45")}>
          <div className="absolute inset-y-1 inset-x-0 overflow-hidden rounded-lg bg-muted-foreground/15">
            <div
              className="h-full bg-[linear-gradient(90deg,#74b8ff,#0a66ff)] transition-[width] duration-200 ease-out"
              style={{ width: spot(at) }}
            />
          </div>
          {levels.map((level, i) => (
            <span
              key={level}
              aria-hidden
              className={cn("absolute top-1/2 size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full", i < at ? "bg-white/60" : "bg-muted-foreground/40")}
              style={{ left: spot(i) }}
            />
          ))}
          <span
            aria-hidden
            className="ag-knob absolute inset-y-0 w-[26px] -translate-x-1/2 rounded-lg border border-black/10 bg-white shadow-[0_1px_4px_rgba(0,0,0,0.2)] transition-[left] duration-200 ease-out"
            style={{ left: spot(at) }}
          />
          <input
            type="range"
            min={0}
            max={levels.length - 1}
            step={1}
            value={at}
            aria-label="Effort"
            aria-valuetext={EFFORTS[levels[at]]}
            onChange={(e) => set(levels[Number(e.target.value)])}
            className="absolute inset-0 m-0 size-full cursor-pointer opacity-0"
          />
        </div>
        <p className="mt-2.5 text-xs leading-5 text-muted-foreground">
          {now === null
            ? "The model decides how long to think."
            : "Higher thinks longer: better for hard work, slower and uses more tokens."}
        </p>
      </PopoverContent>
    </Popover>
  );
}

const PARTS: { key: keyof ContextUse["parts"]; name: string; color: string }[] = [
  { key: "messages", name: "Messages", color: "#2f87ec" },
  { key: "files", name: "Files", color: "#e96a22" },
  { key: "connectors", name: "Connectors", color: "#d94f8f" },
  { key: "tools", name: "System tools", color: "#0aa88a" },
  { key: "skills", name: "Skills", color: "#d28f06" },
  { key: "system", name: "System prompt", color: "#12a82f" },
];

/** What fills the model's window, asked for only when it is opened. */
export function ContextMeter({ session, stamp }: { session: string; stamp: string }) {
  const [use, setUse] = React.useState<ContextUse | null>(null);
  const [failed, setFailed] = React.useState(false);
  React.useEffect(() => {
    let gone = false;
    const timer = setTimeout(() => {
      apiFetch<ContextUse>(`/v1/agent/sessions/${session}/context`).then(
        (got) => !gone && (setUse(got), setFailed(false)),
        () => !gone && setFailed(true)
      );
    }, 400);
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [session, stamp]);
  const share = use ? use.used / use.window : 0;
  const percent = (n: number) => `${((n / (use?.window || 1)) * 100).toFixed(1)}%`;
  return (
    <Popover>
      <PopoverTrigger className={cn(toolButton, "w-9 justify-center px-0")} aria-label={`Context window, ${Math.round(share * 100)}% used`}>
        <svg viewBox="0 0 20 20" className="size-[18px] -rotate-90" aria-hidden>
          <circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="2.5" />
          <circle
            cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" strokeWidth="2.5" pathLength={1}
            strokeDasharray={`${share} 1`} className="transition-[stroke-dasharray] duration-500"
          />
        </svg>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" collisionPadding={12} className="w-[min(23rem,calc(100vw-1.5rem))] p-0">
        {!use ? (
          failed ? (
            <p className="p-4 text-sm text-muted-foreground">The context could not be read. Close this and open it again.</p>
          ) : (
            <Loading label="Counting" className="h-40" />
          )
        ) : (
          <>
            <div className="flex flex-col gap-2.5 p-4">
              <div className="flex items-baseline justify-between gap-3">
                <p className="font-medium">Context window</p>
                <p className="text-sm tabular-nums text-muted-foreground">{Math.round(share * 100)}% used</p>
              </div>
              <div className="flex h-2 overflow-hidden rounded-full bg-muted-foreground/20">
                {PARTS.map((p) => (
                  <span key={p.key} className="h-full transition-[width] duration-500" style={{ width: percent(use.parts[p.key]), background: p.color }} />
                ))}
              </div>
              <p className="text-sm tabular-nums text-muted-foreground">
                {formatTokens(use.used)} of {formatTokens(use.window)} tokens
              </p>
            </div>
            <table className="w-full border-t border-border text-sm">
              <tbody>
                {[...PARTS.map((p) => ({ ...p, n: use.parts[p.key] })), { key: "free", name: "Free space", color: "", n: Math.max(0, use.window - use.used) }]
                  .filter((p) => p.n > 0)
                  .map((p) => (
                    <tr key={p.key}>
                      <th scope="row" className="py-1.5 pl-4 text-left font-normal">
                        <span className="flex items-center gap-2.5">
                          <span className="size-2 shrink-0 rounded-full bg-muted-foreground/30" style={p.color ? { background: p.color } : undefined} />
                          {p.name}
                        </span>
                      </th>
                      <td className="py-1.5 text-right tabular-nums text-muted-foreground">{formatTokens(p.n)}</td>
                      <td className="w-16 py-1.5 pr-4 text-right tabular-nums text-muted-foreground">{percent(p.n)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
            <p className="px-4 pb-4 pt-2 text-xs leading-5 text-muted-foreground">
              When it gets full, the agent sums up the oldest part by itself. Nothing is deleted from this page.
            </p>
          </>
        )}
      </PopoverContent>
    </Popover>
  );
}
