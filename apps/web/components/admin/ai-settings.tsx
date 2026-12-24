"use client";

import { useEffect, useState } from "react";
import { TestModel } from "@/components/model-check";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Input } from "@/components/ui/input";
import { Loading } from "@/components/ui/matrix-loader";
import { Switch } from "@/components/ui/switch";
import { EFFORTS } from "@/components/agent/meters";
import type { Effort } from "@/lib/agent";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";

interface AppSettings {
  model: string;
  fast_model: string;
  context: number;
  sees: boolean | null;
  efforts: Effort[];
  daily_tokens: number;
  agent_closed: boolean;
  offered: string[];
  provider: string;
}

/** Fiberarticle AI and the agent's door, changed without a new deploy. */
export function AiSettings() {
  const [saved, setSaved] = useState<AppSettings | null>(null);
  const [now, setNow] = useState<AppSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [told, setTold] = useState<{ good: boolean; text: string } | null>(null);
  useEffect(() => {
    apiFetch<AppSettings>("/v1/admin/settings").then(
      (got) => {
        setSaved(got);
        setNow(got);
      },
      (e) => setTold({ good: false, text: e instanceof Error ? e.message : "The settings could not be loaded." })
    );
  }, []);
  if (!now || !saved)
    return told ? <Callout tone="error">{told.text}</Callout> : <Loading label="Loading the AI settings" className="h-40" />;
  const set = (values: Partial<AppSettings>) => {
    setNow({ ...now, ...values });
    setTold(null);
  };
  const changed = JSON.stringify(now) !== JSON.stringify(saved);

  async function save() {
    setBusy(true);
    try {
      const body = { ...now, offered: undefined, provider: undefined };
      await apiFetch("/v1/admin/settings", { method: "PUT", body: JSON.stringify(body) });
      setSaved(now);
      setTold({ good: true, text: "Saved. It counts from the next message on." });
    } catch (e) {
      setTold({ good: false, text: e instanceof Error ? e.message : "It was not saved. Try again." });
    }
    setBusy(false);
  }

  const field = "flex min-w-0 flex-col gap-1.5 text-sm font-medium";
  const hint = "text-xs font-normal leading-relaxed text-muted-foreground";
  return (
    <section className="flex flex-col gap-5 rounded-2xl border border-border bg-card p-4 sm:p-6">
      <div>
        <h2 className="font-semibold">Fiberarticle AI and the agent</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          The models for everyone without a key or model of their own, from {now.provider}. The key stays in the server&apos;s settings.
        </p>
      </div>
      <datalist id="offered-models">{now.offered.map((m) => <option key={m} value={m} />)}</datalist>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className={field}>
          Main model
          <Input list="offered-models" value={now.model} onChange={(e) => set({ model: e.target.value.trim() })} />
          <span className={hint}>The agent uses this one, and Max reasoning elsewhere.</span>
        </label>
        <label className={field}>
          Fast model
          <Input list="offered-models" value={now.fast_model} onChange={(e) => set({ fast_model: e.target.value.trim() })} />
          <span className={hint}>For the other features and small jobs. Blank: the main model.</span>
        </label>
        <label className={field}>
          Context window in tokens
          <Input inputMode="numeric" value={now.context || ""} placeholder="Known models: leave blank" onChange={(e) => set({ context: Math.min(20_000_000, Number(e.target.value.replace(/\D/g, ""))) })} />
          <span className={hint}>Up to 1,000,000 and more, as the provider states it for the main model.</span>
        </label>
        <label className={field}>
          Tokens a day for one account
          <Input inputMode="numeric" value={now.daily_tokens || ""} placeholder="No limit" onChange={(e) => set({ daily_tokens: Number(e.target.value.replace(/\D/g, "")) })} />
          <span className={hint}>Only for Fiberarticle AI in the agent. Own keys and own models have no limit.</span>
        </label>
      </div>
      <div className="flex flex-col gap-2 text-sm">
        <span className="font-medium">Effort levels the main model has</span>
        <div className="flex flex-wrap gap-2">
          {(Object.keys(EFFORTS) as Effort[]).map((level) => {
            const on = now.efforts.includes(level);
            return (
              <button
                key={level}
                type="button"
                aria-pressed={on}
                onClick={() => set({ efforts: (Object.keys(EFFORTS) as Effort[]).filter((l) => (l === level ? !on : now.efforts.includes(l))) })}
                className={cn("cursor-pointer rounded-lg border px-3 py-1.5 transition-colors", on ? "border-foreground bg-foreground text-background" : "border-border hover:bg-accent")}
              >
                {EFFORTS[level]}
              </button>
            );
          })}
        </div>
      </div>
      <label className="flex items-center justify-between gap-4 text-sm">
        <span><span className="block font-medium">The main model can see pictures</span><span className={hint}>If not, pictures people attach are read as text only.</span></span>
        <Switch checked={now.sees === true} onCheckedChange={(sees) => set({ sees })} />
      </label>
      <label className="flex items-center justify-between gap-4 border-t border-border pt-5 text-sm">
        <span><span className="block font-medium">The agent is open to every paid account</span><span className={hint}>Off: only admins see it.</span></span>
        <Switch checked={!now.agent_closed} onCheckedChange={(open) => set({ agent_closed: !open })} />
      </label>
      {told && <Callout tone={told.good ? "success" : "error"}>{told.text}</Callout>}
      <div className="flex flex-wrap items-start gap-3">
        <Button loading={busy} disabled={!changed} onClick={save}>Save</Button>
        {!changed && now.model && <TestModel path="/v1/admin/settings/test" />}
      </div>
    </section>
  );
}
