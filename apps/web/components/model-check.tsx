"use client";

import * as React from "react";
import { Check, CircleAlert, Copy } from "lucide-react";
import { askLocalModel, onThisComputer } from "@/components/model-bridge";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { apiFetch } from "@/lib/api";

export interface Trial {
  result: "full" | "words" | "weak";
  note: string;
  window: number;
  sees: boolean;
  levels: string[];
}

export function TrialResult({ trial }: { trial: Trial }) {
  return (
    <Callout tone={trial.result === "weak" ? "warning" : "success"}>
      {trial.note} It {trial.sees ? "can" : "cannot"} see pictures.
    </Callout>
  );
}

/** One small real task for the saved model. */
export function TestModel({ path = "/v1/me/llm-config/test", slow = false }: { path?: string; slow?: boolean }) {
  const [state, setState] = React.useState<{ busy: boolean; trial?: Trial; error?: string }>({ busy: false });
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="button"
          variant="outline"
          disabled={state.busy}
          onClick={async () => {
            setState({ busy: true });
            try {
              setState({ busy: false, trial: await apiFetch<Trial>(path, { method: "POST" }) });
            } catch (e) {
              setState({ busy: false, error: e instanceof Error ? e.message : "The test did not finish. Try again." });
            }
          }}
        >
          Test this model
        </Button>
        {state.busy && (
          <span role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
            <MatrixLoader /> {slow ? "Giving it a small task. On a laptop this can take a few minutes" : "Giving it a small task"}
          </span>
        )}
      </div>
      {state.trial && <TrialResult trial={state.trial} />}
      {state.error && <Callout tone="error">{state.error}</Callout>}
    </div>
  );
}

function Command({ children }: { children: string }) {
  const [done, setDone] = React.useState(false);
  return (
    <span className="flex items-center gap-2 rounded-lg border border-border bg-muted py-1 pl-3 pr-1">
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap font-mono text-xs">{children}</code>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        aria-label={done ? "Copied" : "Copy"}
        onClick={() =>
          navigator.clipboard.writeText(children).then(() => {
            setDone(true);
            setTimeout(() => setDone(false), 1500);
          }, () => undefined)
        }
      >
        {done ? <Check /> : <Copy />}
      </Button>
    </span>
  );
}

/** Finds the model on this computer from this very tab, and says what is
 * missing when it cannot. */
export function LocalSetup({ baseUrl, onPick }: { baseUrl: string; onPick: (model: string) => void }) {
  const [state, setState] = React.useState<"idle" | "busy" | "blocked" | "found">("idle");
  const [models, setModels] = React.useState<string[]>([]);
  const here = onThisComputer(baseUrl);
  const origin = typeof window === "undefined" ? "" : window.location.origin;

  async function look() {
    setState("busy");
    try {
      const res = await askLocalModel(baseUrl.replace(/\/+$/, "") + "/models", { signal: AbortSignal.timeout(60_000) });
      const data = (await res.json()) as { data?: { id: string }[] };
      setModels((data.data ?? []).map((m) => m.id));
      setState("found");
    } catch {
      setState("blocked");
    }
  }

  if (baseUrl && !here)
    return (
      <p className="text-xs leading-relaxed text-muted-foreground">
        This address is called by our server, so it must start with https:// and be open on the internet.
      </p>
    );
  return (
    <div className="flex flex-col gap-3 rounded-2xl border border-border p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 flex-1 basis-60 text-sm">
          Your model stays on this computer. This browser tab passes the messages, so keep Fiberarticle open while it works.
        </p>
        <Button type="button" variant="outline" size="sm" loading={state === "busy"} disabled={!here} onClick={look}>
          Find my models
        </Button>
      </div>
      {state === "found" && (
        <div className="flex flex-col gap-2 text-sm">
          <p className="flex items-center gap-2"><Check className="size-4 text-success" /> Connected. {models.length ? "Choose one:" : "But no model is installed yet."}</p>
          <div className="flex flex-wrap gap-2">
            {models.slice(0, 40).map((m) => (
              <button key={m} type="button" onClick={() => onPick(m)} className="max-w-full cursor-pointer truncate rounded-lg border border-border px-2.5 py-1 hover:bg-accent">
                {m}
              </button>
            ))}
          </div>
        </div>
      )}
      {state === "blocked" && (
        <div className="flex flex-col gap-3 text-sm">
          <p className="flex items-start gap-2"><CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" /> This tab could not reach it. With Ollama, do this once:</p>
          <ol className="flex list-decimal flex-col gap-3 pl-5">
            <li className="min-w-0 pl-1">
              Quit Ollama, then start it so that it allows this website:
              <span className="mt-1.5 flex min-w-0 flex-col gap-1.5">
                <span className="text-xs text-muted-foreground">Mac and Linux</span>
                <Command>{`OLLAMA_ORIGINS=${origin} OLLAMA_CONTEXT_LENGTH=64000 ollama serve`}</Command>
                <span className="text-xs text-muted-foreground">Windows PowerShell</span>
                <Command>{`$env:OLLAMA_ORIGINS="${origin}"; $env:OLLAMA_CONTEXT_LENGTH="64000"; ollama serve`}</Command>
              </span>
            </li>
            <li className="pl-1">Press Find my models again. If the browser asks whether this site may reach your device or local network, press Allow.</li>
          </ol>
          <p className="text-xs leading-relaxed text-muted-foreground">
            It works best in Chrome or Edge on a computer. Safari does not let websites reach your computer.
          </p>
        </div>
      )}
    </div>
  );
}
