"use client";

import * as React from "react";
import MarkdownIt from "markdown-it";
import type { SourceRef } from "@/lib/agent";
import { cn } from "@/lib/utils";

/* Answers of the agent: headings, lists, tables, code, formulas and [n]
 * marks that open their source. HTML in the text is shown as text, never run. */

const md = new MarkdownIt({ html: false, linkify: true, breaks: false });
const { escapeHtml } = md.utils;

md.renderer.rules.link_open = (tokens, i, options, _env, self) => {
  tokens[i].attrSet("target", "_blank");
  tokens[i].attrSet("rel", "noreferrer noopener");
  return self.renderToken(tokens, i, options);
};
// A picture address in a text from the web could report who reads it.
md.renderer.rules.image = (tokens, i) => escapeHtml(tokens[i].content);
md.renderer.rules.table_open = () => '<div class="ag-table"><table>';
md.renderer.rules.table_close = () => "</table></div>";
const code: NonNullable<typeof md.renderer.rules.fence> = (tokens, i) => {
  const language = tokens[i].info.trim().split(/\s+/)[0] ?? "";
  return `<div class="ag-code"><div class="ag-code-head"><span>${escapeHtml(language || "text")}</span><button type="button" data-copy>Copy</button></div><pre><code>${escapeHtml(tokens[i].content)}</code></pre></div>`;
};
md.renderer.rules.fence = code;
md.renderer.rules.code_block = code;

// Formulas: $x$, $$x$$, \(x\) and \[x\].
md.inline.ruler.before("escape", "formula", (state, silent) => {
  const rest = state.src.slice(state.pos);
  const found =
    /^\$\$([^$]+?)\$\$/.exec(rest) ??
    /^\\\[([\s\S]+?)\\\]/.exec(rest) ??
    /^\\\(([\s\S]+?)\\\)/.exec(rest) ??
    // Not money: no space inside the marks, and no digit after them.
    /^\$([^\s$](?:[^$\n]*[^\s$])?)\$(?!\d)/.exec(rest);
  if (!found) return false;
  if (!silent) {
    const token = state.push("formula", "", 0);
    token.content = found[1].trim();
    token.meta = found[0].startsWith("$$") || found[0].startsWith("\\[");
  }
  state.pos += found[0].length;
  return true;
});
md.renderer.rules.formula = (tokens, i) =>
  `<span class="ag-formula" data-formula="${escapeHtml(tokens[i].content)}"${tokens[i].meta ? " data-block" : ""}>${escapeHtml(tokens[i].content)}</span>`;

// [3] and [3, 7-9] point at the sources of this chat.
md.inline.ruler.before("link", "cite", (state, silent) => {
  const found = /^\[(\d{1,3}(?:\s*[,-]\s*\d{1,3})*)\](?!\()/.exec(state.src.slice(state.pos));
  if (!found) return false;
  if (!silent) state.push("cite", "", 0).content = found[1];
  state.pos += found[0].length;
  return true;
});
md.renderer.rules.cite = (tokens, i, _options, env: { known: Set<number> }) => {
  const parts = tokens[i].content.split(/\s*,\s*/).map((part) => {
    const first = Number(part.split("-")[0]);
    return env.known.has(first)
      ? `<button type="button" class="ag-cite" data-cite="${first}">${escapeHtml(part.replace(/\s/g, ""))}</button>`
      : `[${escapeHtml(part)}]`;
  });
  return parts.join("");
};

/** One block for each paragraph, list or table. While an answer streams in
 * only the last one changes, so the rest stays as it is. */
function blocks(text: string, known: Set<number>): string[] {
  const env = { known };
  const tokens = md.parse(text, env);
  const out: string[] = [];
  let from = 0;
  tokens.forEach((token, i) => {
    if (token.level === 0 && token.nesting <= 0) {
      out.push(md.renderer.render(tokens.slice(from, i + 1), md.options, env));
      from = i + 1;
    }
  });
  return out;
}

const Block = React.memo(function Block({ html }: { html: string }) {
  const ref = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => {
    const spots = ref.current?.querySelectorAll<HTMLElement>("[data-formula]");
    if (!spots?.length) return;
    let gone = false;
    (async () => {
      const [{ default: katex }] = await Promise.all([
        import("katex"),
        // @ts-expect-error a stylesheet has no types
        import("katex/dist/katex.min.css"),
      ]);
      if (gone) return;
      spots.forEach((spot) => {
        try {
          katex.render(spot.dataset.formula ?? "", spot, {
            displayMode: "block" in spot.dataset,
            throwOnError: false,
            trust: false,
          });
        } catch {
          // The formula stays readable as it was typed.
        }
      });
    })();
    return () => {
      gone = true;
    };
  }, [html]);
  return <div ref={ref} dangerouslySetInnerHTML={{ __html: html }} />;
});

export function Markdown({
  text,
  sources = [],
  streaming = false,
  onSource,
  className,
}: {
  text: string;
  sources?: SourceRef[];
  streaming?: boolean;
  onSource?: (n: number) => void;
  className?: string;
}) {
  const numbers = sources.map((s) => s.n).join();
  const parts = React.useMemo(
    () => blocks(text, new Set(numbers.split(",").map(Number))),
    [text, numbers]
  );
  function onClick(e: React.MouseEvent) {
    const hit = (e.target as HTMLElement).closest<HTMLElement>("[data-cite],[data-copy]");
    if (!hit) return;
    if (hit.dataset.cite) onSource?.(Number(hit.dataset.cite));
    else {
      const words = hit.closest(".ag-code")?.querySelector("code")?.textContent ?? "";
      navigator.clipboard
        .writeText(words)
        .then(() => {
          hit.textContent = "Copied";
          setTimeout(() => (hit.textContent = "Copy"), 1500);
        })
        .catch(() => undefined);
    }
  }
  return (
    <div className={cn("ag-text", streaming && "ag-streaming", className)} onClick={onClick}>
      {parts.map((html, i) => (
        <Block key={i} html={html} />
      ))}
    </div>
  );
}
