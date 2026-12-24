"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { Loading } from "@/components/ui/matrix-loader";
import { apiFetch } from "@/lib/api";
import type { RunDetail } from "@/lib/types";

export function LegacyRunRedirect({ runId }: { runId: string }) {
  const router = useRouter();

  React.useEffect(() => {
    let cancelled = false;
    apiFetch<RunDetail>(`/v1/runs/${runId}`)
      .then((run) => {
        if (cancelled) return;
        const base =
          run.mode === "literature_review"
            ? "/literature-reviewer"
            : "/researcher";
        router.replace(`${base}/${runId}${window.location.search}`);
      })
      .catch(() => {
        if (!cancelled) router.replace("/dashboard");
      });
    return () => {
      cancelled = true;
    };
  }, [runId, router]);

  return (
    <Loading label="Opening your research" className="min-h-[60vh]" />
  );
}
