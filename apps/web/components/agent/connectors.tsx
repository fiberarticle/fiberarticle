"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ChevronRight } from "lucide-react";
import { Fold } from "@/components/agent/trail";
import { Button } from "@/components/ui/button";
import { Option } from "@/components/agent/option";
import { Callout } from "@/components/ui/callout";
import { Loading } from "@/components/ui/matrix-loader";
import { Switch } from "@/components/ui/switch";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";

export interface Connector {
  name: string;
  title: string;
  about: string;
  note: string;
  status: "off" | "ready" | "expired";
  enabled: boolean;
  tools: { name: string; title: string; reads: boolean }[];
}

const LOGOS: Record<string, string> = { notion: "notion.png", consensus: "consensus.svg", scite: "scite.png" };

/** The service's own logo, in its own colours, on white in both themes. */
export function ServiceLogo({ name, size = 40 }: { name: string; size?: number }) {
  if (!LOGOS[name]) return null;
  return (
    <span
      className="flex shrink-0 items-center justify-center overflow-hidden rounded-[24%] border border-border bg-white"
      style={{ width: size, height: size }}
    >
      <img src={`/connectors/${LOGOS[name]}`} alt="" className="size-[74%] object-contain" />
    </span>
  );
}

function Card({ item, onChange, onProblem }: { item: Connector; onChange: (all: Connector[]) => void; onProblem: (text: string) => void }) {
  const [busy, setBusy] = React.useState<"connect" | "remove" | null>(null);
  const [open, setOpen] = React.useState(false);
  const on = item.status === "ready";

  async function act(what: "connect" | "remove") {
    setBusy(what);
    onProblem("");
    try {
      if (what === "connect") {
        const { url } = await apiFetch<{ url: string }>(`/v1/agent/connectors/${item.name}/connect`, { method: "POST" });
        window.location.assign(url);
        return;
      }
      onChange(await apiFetch<Connector[]>(`/v1/agent/connectors/${item.name}`, { method: "DELETE" }));
    } catch (e) {
      onProblem(e instanceof Error ? e.message : "That did not work. Try again.");
    }
    setBusy(null);
  }

  return (
    <li className="px-4 py-4 sm:px-5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <ServiceLogo name={item.name} size={44} />
        <div className="min-w-0 flex-1 basis-48">
          <p className="font-semibold">{item.title}</p>
          <p className="text-sm text-muted-foreground">{item.about}</p>
          {item.status === "expired" && <p className="mt-0.5 text-sm text-destructive">The sign-in has ended. Connect it again.</p>}
          {item.status === "off" && item.note && <p className="mt-0.5 text-xs text-muted-foreground">{item.note}</p>}
        </div>
        {on ? (
          <span className="flex items-center gap-2 text-sm">
            <Switch
              checked={item.enabled}
              aria-label={`Let the agent use ${item.title}`}
              onCheckedChange={(enabled) =>
                apiFetch<Connector[]>(`/v1/agent/connectors/${item.name}`, { method: "PATCH", body: JSON.stringify({ enabled }) }).then(
                  onChange,
                  () => onProblem("That was not saved. Try again.")
                )
              }
            />
            <span className="w-7">{item.enabled ? "On" : "Off"}</span>
          </span>
        ) : (
          <Button loading={busy === "connect"} onClick={() => act("connect")}>Connect</Button>
        )}
      </div>
      {on && (
        <div className="mt-2 pl-[60px] max-sm:pl-0">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className="flex cursor-pointer items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
          >
            {item.tools.length} tools
            <ChevronRight className={cn("size-4 transition-transform duration-200", open && "rotate-90")} />
          </button>
          <Fold open={open}>
            <ul className="mt-2 grid gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2">
              {item.tools.map((t) => (
                <li key={t.name} className="flex min-w-0 justify-between gap-3">
                  <span className="min-w-0 truncate" title={t.title}>{t.title}</span>
                  <span className="shrink-0 text-muted-foreground">{t.reads ? "Reads" : "Asks you first"}</span>
                </li>
              ))}
            </ul>
            <Option look="line" className="mt-3" busy={busy === "remove"} onClick={() => act("remove")}>
              Remove {item.title}
            </Option>
          </Fold>
        </div>
      )}
    </li>
  );
}

export function Connectors() {
  const [all, setAll] = React.useState<Connector[] | null>(null);
  const [problem, setProblem] = React.useState("");
  React.useEffect(() => {
    apiFetch<Connector[]>("/v1/agent/connectors").then(setAll, (e) => {
      setAll([]);
      setProblem(e instanceof Error ? e.message : "The connectors could not be loaded.");
    });
  }, []);
  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-5">
      <header>
        <h1 className="text-2xl font-semibold">Connectors</h1>
        <p className="mt-1 text-muted-foreground">
          Let the agent work with your other services. It reads when it needs to, and asks you every time before it
          changes, sends or deletes something there.
        </p>
      </header>
      {problem && <Callout tone="error">{problem}</Callout>}
      {all === null ? (
        <Loading label="Loading your connectors" className="h-60" />
      ) : (
        all.length > 0 && (
          <ul className="divide-y divide-border rounded-2xl border border-border bg-card">
            {all.map((item) => (
              <Card key={item.name} item={item} onChange={setAll} onProblem={setProblem} />
            ))}
          </ul>
        )
      )}
      <p className="text-sm text-muted-foreground">
        You sign in on the service&apos;s own page, so we never see your password. What it gives us is stored encrypted,
        and Remove deletes it.
      </p>
    </div>
  );
}

export function FinishConnecting() {
  const router = useRouter();
  const asked = useSearchParams();
  const [problem, setProblem] = React.useState<string | null>(null);
  const once = React.useRef(false);
  React.useEffect(() => {
    if (once.current) return;
    once.current = true;
    const [state, code] = [asked.get("state"), asked.get("code")];
    if (!state || !code) {
      setProblem(
        asked.get("error") === "access_denied"
          ? "You did not allow the connection, so nothing was connected."
          : "The service did not finish the sign-in. Start again."
      );
      return;
    }
    // The code is worth something until it is used, so it leaves the address.
    window.history.replaceState(null, "", "/connect/callback");
    apiFetch("/v1/agent/connectors/finish", {
      method: "POST",
      body: JSON.stringify({ state, code, issuer: asked.get("iss") }),
    }).then(
      () => router.replace("/connectors"),
      (e) => setProblem(e instanceof Error ? e.message : "The sign-in did not finish. Start again.")
    );
  }, [asked, router]);
  if (!problem) return <Loading label="Connecting" className="min-h-[60vh]" />;
  return (
    <div className="mx-auto flex max-w-md flex-col gap-4 py-20">
      <Callout tone="error">{problem}</Callout>
      <Button asChild className="self-start"><Link href="/connectors">Back to Connectors</Link></Button>
    </div>
  );
}
