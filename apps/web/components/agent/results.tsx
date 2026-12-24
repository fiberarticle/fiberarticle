"use client";

import * as React from "react";
import Link from "next/link";
import {
  AppWindow, Download, ExternalLink, File as FileIcon, FileText, FolderArchive, Image as ImageIcon, NotebookPen, RotateCw, Table2, X,
} from "lucide-react";
import { Markdown } from "@/components/agent/markdown";
import { Button } from "@/components/ui/button";
import { Loading, MatrixLoader } from "@/components/ui/matrix-loader";
import { apiFetch } from "@/lib/api";
import { fetchFile, formatSize, saveFile, usePicture, workPath, type Show, type SourceRef } from "@/lib/agent";
import type { Extraction } from "@/lib/types";
import { cn } from "@/lib/utils";

export type View =
  | { kind: "work"; path: string; title: string; as: string; version: string }
  | { kind: "sources"; n?: number }
  | { kind: "files" }
  | { kind: "papers"; id: string; title: string };

const PICTURE = /\.(png|jpe?g|webp|gif)$/i;
const viewAs = (path: string) =>
  PICTURE.test(path) ? "picture" : /\.(html?|svg)$/i.test(path) ? "page" : /\.(csv|tsv)$/i.test(path) ? "table"
  : /\.pdf$/i.test(path) ? "pdf" : /\.(xlsx?|docx?|pptx?|zip|gz|parquet|mp[34]|wav|woff2?|ttf|ico|pkl|npy|npz|db|sqlite)$/i.test(path) ? "file" : "text";

function SaveButton({ path, name, label, small = true }: { path: string; name: string; label?: string; small?: boolean }) {
  const [state, setState] = React.useState<"ready" | "busy" | "failed">("ready");
  return (
    <Button
      size={label ? "sm" : "icon-sm"}
      variant={label ? "outline" : "ghost"}
      loading={state === "busy"}
      aria-label={label ? undefined : `Download ${name}`}
      onClick={async (e) => {
        e.stopPropagation();
        setState("busy");
        try {
          await saveFile(path, name);
          setState("ready");
        } catch {
          setState("failed");
        }
      }}
      className={cn(!small && "w-full")}
    >
      <Download /> {state === "failed" && label ? "Try again" : label}
    </Button>
  );
}

const fileName = (title: string, end: string) => `${title.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "").slice(0, 80) || "file"}.${end}`;

function Row({ icon: Icon, title, note, children, onOpen }: { icon: React.ComponentType<{ className?: string; strokeWidth?: number }>; title: string; note: string; children?: React.ReactNode; onOpen?: () => void }) {
  const words = (
    <>
      <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-muted">
        <Icon className="size-5" strokeWidth={1.75} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium">{title}</span>
        <span className="block truncate text-sm text-muted-foreground">{note}</span>
      </span>
    </>
  );
  return (
    <div className="ag-in flex w-full max-w-lg items-center gap-2 rounded-2xl border border-border bg-card p-2.5 pr-3">
      {onOpen ? (
        <button type="button" onClick={onOpen} className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-lg text-left">
          {words}
        </button>
      ) : (
        <span className="flex min-w-0 flex-1 items-center gap-3">{words}</span>
      )}
      <span className="flex shrink-0 items-center gap-1">{children}</span>
    </div>
  );
}

interface Venue {
  name: string; kind: string; publisher?: string; quartile?: string; core?: string; scopus?: boolean; open_access?: boolean;
  fee?: string; fee_amount?: number; review_weeks?: number; url?: string; fit_label?: string;
}

function Venues({ venues }: { venues: Venue[] }) {
  const [all, setAll] = React.useState(false);
  return (
    <div className="ag-in w-full overflow-hidden rounded-2xl border border-border bg-card">
      <ul className="divide-y divide-border">
        {(all ? venues : venues.slice(0, 5)).map((v, i) => (
          <li key={i} className="flex gap-3 px-3.5 py-3">
            <span className="w-5 shrink-0 text-right text-sm leading-6 tabular-nums text-muted-foreground">{i + 1}</span>
            <span className="min-w-0 flex-1">
              {v.url ? (
                <a href={v.url} target="_blank" rel="noreferrer noopener" className="break-words font-medium leading-6 underline-offset-4 hover:underline">{v.name}</a>
              ) : (
                <span className="break-words font-medium leading-6">{v.name}</span>
              )}
              <span className="block break-words text-sm text-muted-foreground">
                {[v.publisher, v.quartile ?? (v.core && `CORE ${v.core}`), v.scopus && "Scopus", v.open_access && "open access", v.fee, v.review_weeks && `about ${v.review_weeks} weeks to review`].filter(Boolean).join(", ")}
              </span>
            </span>
            {v.fit_label && <span className="shrink-0 text-sm text-muted-foreground max-sm:hidden">{v.fit_label}</span>}
          </li>
        ))}
      </ul>
      {venues.length > 5 && (
        <button type="button" onClick={() => setAll(!all)} className="w-full cursor-pointer border-t border-border py-2.5 text-sm text-muted-foreground hover:text-foreground">
          {all ? "Show fewer" : `Show all ${venues.length}`}
        </button>
      )}
    </div>
  );
}

function BigPicture({ path, version, title, onOpen }: { path: string; version: string; title: string; onOpen: () => void }) {
  const { url, failed } = usePicture(path, version);
  if (failed) return <p className="text-sm text-muted-foreground">{title} is not there any more.</p>;
  return (
    <figure className="ag-in flex w-full max-w-xl flex-col gap-2">
      <button type="button" onClick={onOpen} aria-label={`Open ${title}`} className="cursor-pointer overflow-hidden rounded-2xl border border-border bg-white">
        {url ? <img src={url} alt={title} className="block h-auto w-full" /> : <span className="flex aspect-[3/2] items-center justify-center text-[#666]"><MatrixLoader size="lg" label="Loading the picture" /></span>}
      </button>
      <figcaption className="flex items-center gap-2 text-sm text-muted-foreground">
        <span className="min-w-0 flex-1 truncate">{title}</span>
        <SaveButton path={path} name={path.split("/").pop() ?? title} />
      </figcaption>
    </figure>
  );
}

export function ResultCard({ show, session, version, onOpen }: { show: Show; session: string; version: string; onOpen: (view: View) => void }) {
  const text = (k: string) => (show[k] === undefined || show[k] === null ? "" : String(show[k]));
  const title = text("title");
  if (show.result) {
    const path = text("result");
    const as = text("as");
    const open = () => onOpen({ kind: "work", path, title, as, version });
    if (as === "folder")
      return (
        <Row icon={FolderArchive} title={title} note={`${text("files")} files`}>
          <SaveButton path={`/v1/agent/sessions/${session}/work.zip?folder=${encodeURIComponent(path)}`} name={`${path.split("/").pop()}.zip`} label="ZIP" />
        </Row>
      );
    if (as === "picture") return <BigPicture path={workPath(session, path)} version={version} title={title} onOpen={open} />;
    const icon = as === "page" ? AppWindow : as === "table" ? Table2 : as === "file" ? FileIcon : FileText;
    return (
      <Row icon={icon} title={title} note={path} onOpen={as === "file" ? undefined : open}>
        {as !== "file" && <Button size="sm" variant="outline" onClick={open}>Open</Button>}
        <SaveButton path={workPath(session, path)} name={path.split("/").pop() ?? path} label={as === "file" ? "Download" : undefined} />
      </Row>
    );
  }
  if (show.download) {
    const end = { docx: "docx", pdf: "pdf", latex: "zip", html: "html", csv: "csv" }[text("format")] ?? "file";
    return (
      <Row icon={FileText} title={title} note={{ docx: "Word file", pdf: "PDF", latex: "LaTeX project", html: "Web page", csv: "Table (CSV)" }[text("format")] ?? "File"}>
        <SaveButton path={text("download")} name={fileName(title, end)} label="Download" />
      </Row>
    );
  }
  if (Array.isArray(show.venues)) return <Venues venues={show.venues as Venue[]} />;
  if (show.document_id)
    return (
      <Row icon={NotebookPen} title={title} note={`${text("sections")} sections, ${Number(show.words ?? 0).toLocaleString()} words`}>
        <Button size="sm" variant="outline" asChild><Link href={`/article-writer/${text("document_id")}`}>Open</Link></Button>
      </Row>
    );
  if (show.table_id)
    return (
      <Row icon={Table2} title={title} note={`${text("rows")} papers`}>
        <Button size="sm" variant="outline" onClick={() => onOpen({ kind: "papers", id: text("table_id"), title })}>Open</Button>
        <SaveButton path={`/v1/agent/tables/${text("table_id")}/csv`} name={fileName(title, "csv")} />
      </Row>
    );
  if (show.run_id)
    return (
      <Row icon={FileText} title={title || "Research report"} note={`${text("papers")} papers`}>
        <Button size="sm" variant="outline" asChild>
          <Link href={`/${show.mode === "literature_review" ? "literature-reviewer" : "researcher"}/${text("run_id")}`}>Open</Link>
        </Button>
      </Row>
    );
  return null;
}

// ------------------------------------------------------------- the side panel

const CDN = "https://cdn.jsdelivr.net https://unpkg.com https://cdnjs.cloudflare.com";
const FONTS = "https://fonts.googleapis.com https://fonts.gstatic.com";
/* The page runs in a frame without our sign-in, storage or network: only the
   well-known homes of libraries and fonts can be loaded from. */
const RULES = `default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: ${CDN}; style-src 'unsafe-inline' ${CDN} ${FONTS}; font-src data: ${CDN} ${FONTS}; img-src data: blob:; media-src data: blob:; worker-src blob:; form-action 'none'; base-uri 'none'`;

async function asData(blob: Blob, kind: string): Promise<string> {
  const reader = new FileReader();
  return new Promise((done, fail) => {
    reader.onload = () => done(String(reader.result).replace(/^data:[^;,]*/, `data:${kind}`));
    reader.onerror = fail;
    reader.readAsDataURL(blob);
  });
}

/** One self-contained page: the files beside it are put inside, because the
 * frame cannot fetch them itself. */
async function buildPage(session: string, path: string): Promise<string> {
  const source = await (await fetchFile(workPath(session, path))).text();
  if (/\.svg$/i.test(path)) {
    return `<!doctype html><meta http-equiv="Content-Security-Policy" content="${RULES}"><style>html,body{height:100%;margin:0}body{display:grid;place-items:center;background:#fff}svg{max-width:96%;max-height:96%}</style>${source}`;
  }
  const page = new DOMParser().parseFromString(source, "text/html");
  const near = (address: string | null) => {
    if (!address || /^([a-z][a-z\d+.-]*:|\/\/|#)/i.test(address)) return null;
    const parts = address.startsWith("/") ? [] : path.split("/").slice(0, -1);
    for (const part of address.split(/[?#]/)[0].split("/")) {
      if (part === "..") parts.pop();
      else if (part && part !== ".") parts.push(decodeURIComponent(part));
    }
    return parts.join("/");
  };
  await Promise.all(
    [...page.querySelectorAll<HTMLElement>("script[src],link[rel~=stylesheet][href],img[src],source[src],video[src],audio[src]")].map(async (el) => {
      const name = el.tagName === "LINK" ? "href" : "src";
      const at = near(el.getAttribute(name));
      if (!at) return;
      try {
        const file = await fetchFile(workPath(session, at));
        if (el.tagName === "SCRIPT") {
          el.textContent = (await file.text()).replace(/<\/script/gi, "<\\/script");
          el.removeAttribute("src");
        } else if (el.tagName === "LINK") {
          const style = page.createElement("style");
          style.textContent = await file.text();
          el.replaceWith(style);
        } else {
          const kind = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", svg: "image/svg+xml", mp4: "video/mp4", mp3: "audio/mpeg", wav: "audio/wav" }[at.split(".").pop()?.toLowerCase() ?? ""];
          el.setAttribute(name, await asData(file, kind ?? "application/octet-stream"));
        }
      } catch {
        // It shows as missing, like in any browser.
      }
    })
  );
  page.querySelectorAll('meta[http-equiv="Content-Security-Policy" i], meta[http-equiv="refresh" i], base').forEach((m) => m.remove());
  const rules = page.createElement("meta");
  rules.httpEquiv = "Content-Security-Policy";
  rules.content = RULES;
  page.head.prepend(rules);
  return `<!doctype html>${page.documentElement.outerHTML}`;
}

function parseTable(text: string, mark: string): string[][] {
  const rows: string[][] = [[""]];
  let quoted = false;
  for (let i = 0; i < text.length && rows.length <= 1001; i++) {
    const c = text[i];
    const row = rows[rows.length - 1];
    if (quoted) {
      if (c !== '"') row[row.length - 1] += c;
      else if (text[i + 1] === '"') row[row.length - 1] += text[++i];
      else quoted = false;
    } else if (c === '"' && row[row.length - 1] === "") quoted = true;
    else if (c === mark) row.push("");
    else if (c === "\n") rows.push([""]);
    else if (c !== "\r") row[row.length - 1] += c;
  }
  return rows.filter((r) => r.length > 1 || r[0] !== "");
}

function WorkView({ session, view }: { session: string; view: Extract<View, { kind: "work" }> }) {
  const { path, as, version } = view;
  const [got, setGot] = React.useState<{ text?: string; url?: string; failed?: boolean }>({});
  const [again, setAgain] = React.useState(0);
  React.useEffect(() => {
    let gone = false;
    let url: string | undefined;
    setGot({});
    (async () => {
      try {
        if (as === "page") {
          const text = await buildPage(session, path);
          if (!gone) setGot({ text });
          return;
        }
        const file = await fetchFile(workPath(session, path));
        if (gone) return;
        if (as === "picture" || as === "pdf") {
          url = URL.createObjectURL(as === "pdf" ? new Blob([file], { type: "application/pdf" }) : file);
          setGot({ url });
        } else setGot({ text: file.size > 3_000_000 ? `${(await file.slice(0, 3_000_000).text())}\n[...]` : await file.text() });
      } catch {
        if (!gone) setGot({ failed: true });
      }
    })();
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [session, path, as, version, again]);

  if (got.failed) return <p className="p-6 text-center text-sm text-muted-foreground">This file could not be opened. It may have been removed.</p>;
  if (got.text === undefined && !got.url) return <Loading label="Opening" className="h-full" />;
  if (as === "page")
    return (
      <div className="relative h-full">
        <iframe title={view.title} sandbox="allow-scripts allow-forms allow-modals" srcDoc={got.text} className="block size-full border-0 bg-white" />
        <Button size="icon-sm" variant="secondary" aria-label="Load the page again" onClick={() => setAgain((n) => n + 1)} className="absolute bottom-3 right-3"><RotateCw /></Button>
      </div>
    );
  if (as === "picture") return <div className="flex h-full items-center justify-center overflow-auto bg-white p-4"><img src={got.url} alt={view.title} className="max-h-full max-w-full object-contain" /></div>;
  if (as === "pdf") return <iframe title={view.title} src={got.url} className="block size-full border-0" />;
  if (as === "table") {
    const rows = parseTable(got.text ?? "", path.endsWith(".tsv") ? "\t" : ",");
    const wide = Math.max(...rows.map((r) => r.length), 1);
    return (
      <div className="h-full overflow-auto">
        <table className="min-w-full text-sm">
          <thead className="sticky top-0 bg-muted text-left">
            <tr>{Array.from({ length: wide }, (_, c) => <th key={c} className="whitespace-nowrap px-3 py-2 font-medium">{rows[0]?.[c]}</th>)}</tr>
          </thead>
          <tbody>
            {rows.slice(1, 1001).map((row, r) => (
              <tr key={r} className="border-t border-border">{Array.from({ length: wide }, (_, c) => <td key={c} className="max-w-80 truncate px-3 py-1.5 tabular-nums" title={row[c]}>{row[c]}</td>)}</tr>
            ))}
          </tbody>
        </table>
        {rows.length > 1000 && <p className="p-3 text-sm text-muted-foreground">The first 1,000 rows. Download the file for all of them.</p>}
      </div>
    );
  }
  if (/\.md$/i.test(path)) return <div className="h-full overflow-auto p-5"><Markdown text={got.text ?? ""} /></div>;
  return <pre className="h-full overflow-auto p-4 font-mono text-xs leading-5">{got.text}</pre>;
}

/** A table filled from papers. A click on a cell shows the words it is from. */
function PapersView({ id }: { id: string }) {
  const [table, setTable] = React.useState<Extraction | null | "gone">(null);
  const [open, setOpen] = React.useState<string | null>(null);
  React.useEffect(() => {
    setTable(null);
    apiFetch<Extraction>(`/v1/agent/tables/${id}`).then(setTable, () => setTable("gone"));
  }, [id]);
  if (table === "gone") return <p className="p-6 text-center text-sm text-muted-foreground">This table is not there any more.</p>;
  if (!table) return <Loading label="Opening the table" className="h-full" />;
  return (
    <div className="h-full overflow-auto">
      <table className="min-w-full text-sm">
        <thead className="sticky top-0 bg-muted text-left">
          <tr>
            <th className="min-w-52 px-3 py-2 font-medium">Paper</th>
            {table.columns.map((c) => <th key={c.name} className="min-w-44 px-3 py-2 font-medium">{c.name}</th>)}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row) => (
            <tr key={row.paper_id} className="border-t border-border align-top">
              <td className="px-3 py-2.5 font-medium">
                {row.title}
                {row.year && <span className="block text-xs font-normal text-muted-foreground">{row.year}</span>}
              </td>
              {table.columns.map((c) => {
                const cell = row.cells[c.name];
                const key = `${row.paper_id}:${c.name}`;
                return (
                  <td key={c.name} className="px-3 py-2.5">
                    {cell?.quote ? (
                      <button type="button" aria-expanded={open === key} onClick={() => setOpen(open === key ? null : key)} className="cursor-pointer text-left underline decoration-muted-foreground/50 decoration-dotted underline-offset-4">
                        {cell.value}
                      </button>
                    ) : (
                      <span className="text-muted-foreground">{cell?.value ?? ""}</span>
                    )}
                    {open === key && <q className="ag-in mt-1.5 block text-xs leading-5 text-muted-foreground">{cell?.quote}</q>}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FilesView({ session, onOpen }: { session: string; onOpen: (view: View) => void }) {
  const [files, setFiles] = React.useState<{ path: string; size: number; changed: number }[] | null>(null);
  React.useEffect(() => {
    apiFetch<{ path: string; size: number; changed: number }[]>(`/v1/agent/sessions/${session}/work`).then(setFiles, () => setFiles([]));
  }, [session]);
  if (!files) return <Loading label="Loading the files" className="h-full" />;
  if (!files.length) return <p className="p-6 text-center text-sm text-muted-foreground">The agent has not made any files in this chat.</p>;
  return (
    <div className="flex h-full flex-col">
      <ul className="min-h-0 flex-1 overflow-y-auto p-2">
        {files.map((f) => {
          const as = viewAs(f.path);
          return (
            <li key={f.path} className="flex items-center gap-1 rounded-lg pr-1 hover:bg-accent">
              <button
                type="button"
                disabled={as === "file"}
                onClick={() => onOpen({ kind: "work", path: f.path, title: f.path.split("/").pop() ?? f.path, as, version: String(f.changed) })}
                className="flex min-w-0 flex-1 items-center gap-2.5 px-2 py-2 text-left text-sm enabled:cursor-pointer"
              >
                {as === "picture" ? <ImageIcon className="size-4 shrink-0" /> : <FileIcon className="size-4 shrink-0" />}
                <span className="min-w-0 flex-1 truncate" title={f.path}>{f.path}</span>
                <span className="shrink-0 text-xs text-muted-foreground">{formatSize(f.size)}</span>
              </button>
              <SaveButton path={workPath(session, f.path)} name={f.path.split("/").pop() ?? f.path} />
            </li>
          );
        })}
      </ul>
      <div className="border-t border-border p-3">
        <SaveButton small={false} path={`/v1/agent/sessions/${session}/work.zip`} name="workspace.zip" label="Download all as ZIP" />
      </div>
    </div>
  );
}

function SourcesView({ sources, n }: { sources: SourceRef[]; n?: number }) {
  const list = React.useRef<HTMLOListElement>(null);
  React.useEffect(() => {
    if (n) list.current?.querySelector(`[data-n="${n}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [n]);
  if (!sources.length) return <p className="p-6 text-center text-sm text-muted-foreground">No sources yet.</p>;
  return (
    <ol ref={list} className="h-full overflow-y-auto p-2">
      {sources.map((s) => {
        const link = s.url ?? (s.doi ? `https://doi.org/${s.doi}` : undefined);
        const names = Array.isArray(s.authors) ? s.authors : s.authors ? [s.authors] : [];
        return (
          <li key={s.n} data-n={s.n} className={cn("flex gap-3 rounded-xl px-3 py-3 transition-colors", s.n === n && "bg-accent")}>
            <span className="w-6 shrink-0 text-right text-sm leading-6 tabular-nums text-muted-foreground">{s.n}</span>
            <span className="min-w-0 flex-1">
              <span className="block break-words font-medium leading-6">{s.title ?? s.url}</span>
              <span className="block break-words text-sm text-muted-foreground">
                {[names.length > 3 ? `${names[0]} and others` : names.join(", "), s.venue, s.year].filter(Boolean).join(", ")}
              </span>
              {link && /^https?:/.test(link) && (
                <a href={link} target="_blank" rel="noreferrer noopener" className="mt-0.5 inline-flex max-w-full items-center gap-1 text-sm text-primary underline-offset-4 hover:underline">
                  <span className="truncate">{link.replace(/^https?:\/\/(www\.)?/, "")}</span> <ExternalLink className="size-3.5 shrink-0" />
                </a>
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** Beside the chat on a computer, over it on a phone. */
export function Panel({ view, session, sources, onOpen, onClose }: { view: View; session: string; sources: SourceRef[]; onOpen: (view: View) => void; onClose: () => void }) {
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !e.defaultPrevented && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const title = view.kind === "work" || view.kind === "papers" ? view.title : view.kind === "files" ? "Files" : `Sources (${sources.length})`;
  return (
    <aside aria-label={title} className="ag-panel fixed inset-0 z-[45] flex flex-col bg-background lg:static lg:z-auto lg:w-[46%] lg:min-w-[24rem] lg:shrink-0 lg:border-l lg:border-border">
      <div className="flex h-14 shrink-0 items-center gap-1 border-b border-border pl-4 pr-2">
        <p className="min-w-0 flex-1 truncate font-medium">{title}</p>
        {view.kind === "work" && (
          <>
            <Button size="sm" variant="ghost" onClick={() => onOpen({ kind: "files" })}>All files</Button>
            <SaveButton path={workPath(session, view.path)} name={view.path.split("/").pop() ?? view.path} />
          </>
        )}
        {view.kind === "papers" && <SaveButton path={`/v1/agent/tables/${view.id}/csv`} name={fileName(view.title, "csv")} />}
        <Button size="icon-sm" variant="ghost" aria-label="Close" onClick={onClose}><X /></Button>
      </div>
      <div className="min-h-0 flex-1">
        {view.kind === "work" ? <WorkView session={session} view={view} /> : view.kind === "papers" ? <PapersView id={view.id} /> : view.kind === "files" ? <FilesView session={session} onOpen={onOpen} /> : <SourcesView sources={sources} n={view.n} />}
      </div>
    </aside>
  );
}
