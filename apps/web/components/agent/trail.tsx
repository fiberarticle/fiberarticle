"use client";

import * as React from "react";
import {
  Bookmark, BookMarked, BookOpen, ChevronRight, CircleHelp, Download, File as FileIcon, FileCheck2, Files, FlaskConical,
  Folder, Globe, Library, ListTodo, NotebookPen, Paintbrush, Pencil, Presentation, Search, Table2, Terminal, Undo2, Users,
  type LucideIcon,
} from "lucide-react";
import { Markdown } from "@/components/agent/markdown";
import { titleOf, type Item, type Turn } from "@/components/agent/turns";
import { VERBS } from "@/components/agent/verbs";
import { TextShimmer } from "@/components/prompt-kit/text-shimmer";
import { Option } from "@/components/agent/option";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { formatTime, useNow, usePicture, workPath, type SourceRef } from "@/lib/agent";
import { cn } from "@/lib/utils";

const ICONS: Record<string, LucideIcon> = {
  search_papers: Search, search_my_papers: Library, list_my_work: Folder, search_wikipedia: Globe, open_page: Globe,
  read_paper: BookOpen, read_research: BookOpen, read_file: BookOpen, read_article: BookOpen, view_file: BookOpen,
  look_at_picture: BookOpen, list_files: Files, list_workspace: Folder, add_file_as_paper: Library,
  start_research: FlaskConical, wait_for_research: FlaskConical, make_table: Table2, find_journals: Search,
  update_plan: ListTodo, load_skill: BookMarked, ask_user: CircleHelp, remember: Bookmark, use_helpers: Users,
  write_file: FileIcon, change_file: Pencil, run_command: Terminal, show_result: Presentation,
  create_article: NotebookPen, edit_article: Pencil, undo_article_change: Undo2, style_article: Paintbrush,
  check_article: FileCheck2, give_download: Download,
};

/** Opens and closes its content smoothly, whatever height it has. */
export function Fold({ open, children }: { open: boolean; children: React.ReactNode }) {
  // Kept until the closing is over, and never built before it is wanted.
  const [here, setHere] = React.useState(open);
  React.useEffect(() => {
    if (open) return setHere(true);
    const timer = setTimeout(() => setHere(false), 260);
    return () => clearTimeout(timer);
  }, [open]);
  return (
    <div className="ag-fold" data-open={open && here} inert={!open}>
      <div className="min-h-0 overflow-hidden">{(open || here) && children}</div>
    </div>
  );
}

/** The logo of a connected service, small enough for the line. */
function ServiceMark({ name }: { name: string }) {
  const file = { notion: "notion.png", consensus: "consensus.svg", scite: "scite.png" }[name];
  return file ? <img src={`/connectors/${file}`} alt="" className="size-[18px] rounded-[4px] bg-white object-contain" /> : dot;
}

function Row({
  mark,
  last,
  children,
}: {
  mark: React.ReactNode;
  last: boolean;
  children: React.ReactNode;
}) {
  return (
    <li className="ag-row relative flex gap-3 pb-3.5 last:pb-0">
      {!last && <span aria-hidden className="absolute bottom-0 left-[9.5px] top-6 w-px bg-border" />}
      <span aria-hidden className="flex h-6 w-5 shrink-0 items-center justify-center text-foreground/80">
        {mark}
      </span>
      <div className="min-w-0 flex-1">{children}</div>
    </li>
  );
}

const dot = <span className="size-[7px] rounded-full bg-muted-foreground/70" />;

/** The first sentence says what a thought is about; a click opens the rest. */
function Thought({ text, last, live = false }: { text: string; last: boolean; live?: boolean }) {
  const [open, setOpen] = React.useState(false);
  const clean = text.replace(/\*\*/g, "").replace(/\s+/g, " ").trim();
  const sentences = clean.match(/[^.!?]+(?:[.!?]+(?=\s|$)|$)/g) ?? [clean];
  // While it is being thought, the newest whole sentence is the news.
  const line = (live ? sentences.slice(-2)[0] : sentences[0]).trim();
  const more = clean.length > line.length + 3;
  return (
    <Row mark={dot} last={last}>
      <button
        type="button"
        disabled={!more}
        aria-expanded={more ? open : undefined}
        onClick={() => setOpen(!open)}
        className="block w-full min-w-0 text-left text-[15px] leading-6 text-muted-foreground enabled:cursor-pointer enabled:hover:text-foreground"
      >
        <span className={cn("break-words", !open && "line-clamp-2")}>{line}</span>
      </button>
      {more && (
        <Fold open={open}>
          <p className="whitespace-pre-wrap break-words pt-1.5 text-sm leading-6 text-muted-foreground">
            {text.trim()}
          </p>
        </Fold>
      )}
    </Row>
  );
}

function Thumb({ path, version }: { path: string; version: string }) {
  const { url, failed } = usePicture(path, version);
  if (failed) return null;
  return (
    <span className="block h-10 w-16 shrink-0 overflow-hidden rounded-md border border-border bg-muted">
      {url && <img src={url} alt="" className="size-full object-cover" />}
    </span>
  );
}

function Mono({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <pre
      className={cn(
        "max-h-72 overflow-auto rounded-lg border border-border bg-card p-3 font-mono text-xs leading-5",
        className
      )}
    >
      {children}
    </pre>
  );
}

/** What a step did, in full, for whoever wants to look. */
function Detail({
  item,
  session,
  sources,
  onSource,
}: {
  item: Extract<Item, { kind: "step" }>;
  session: string;
  sources: SourceRef[];
  onSource: (n: number) => void;
}) {
  const { done, live } = item;
  const show = { ...(live?.facts ?? {}), ...(done?.show ?? {}) } as Record<string, unknown>;
  const list = <T,>(value: unknown) => (Array.isArray(value) ? (value as T[]) : []);
  const numbers = list<number>(show.sources);
  const out: React.ReactNode[] = [];
  if (done?.error) out.push(<p key="e" className="break-words text-sm text-destructive">{done.error}</p>);
  if (show.command) out.push(<Mono key="c">{String(show.command)}</Mono>);
  if (show.output) out.push(<Mono key="o" className="bg-muted">{String(show.output)}</Mono>);
  if (show.diff)
    out.push(
      <Mono key="d">
        {String(show.diff).split("\n").map((line, i) => (
          <span
            key={i}
            className={cn(
              "block min-w-max",
              line.startsWith("+") && "bg-success/15",
              line.startsWith("-") && "bg-destructive/12"
            )}
          >
            {line || " "}
          </span>
        ))}
      </Mono>
    );
  if (list(show.pictures).length)
    out.push(
      <div key="p" className="flex flex-wrap gap-2">
        {list<string>(show.pictures).map((p) => (
          <Picture key={p} path={workPath(session, p)} version={String(done?.id)} name={p} />
        ))}
      </div>
    );
  if (numbers.length)
    out.push(
      <ul key="s" className="flex flex-col gap-0.5">
        {numbers.map((n) => {
          const source = sources.find((s) => s.n === n);
          return (
            <li key={n}>
              <button
                type="button"
                onClick={() => onSource(n)}
                className="flex w-full cursor-pointer gap-2 rounded-md px-1.5 py-1 text-left text-sm text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <span className="w-6 shrink-0 text-right tabular-nums">{n}</span>
                <span className="min-w-0 flex-1 truncate">{source?.title ?? source?.url ?? "Source"}</span>
                {source?.year && <span className="shrink-0 tabular-nums">{source.year}</span>}
              </button>
            </li>
          );
        })}
      </ul>
    );
  if (list(show.answers).length)
    out.push(
      <dl key="a" className="flex flex-col gap-2 text-sm">
        {list<{ question: string; answer: string }>(show.answers).map((a, i) => (
          <div key={i}>
            <dt className="text-muted-foreground">{a.question}</dt>
            <dd className="break-words font-medium">{a.answer}</dd>
          </div>
        ))}
      </dl>
    );
  if (list(show.helpers).length)
    out.push(
      <ul key="h" className="flex flex-col gap-2 text-sm">
        {list<{ task: string; line: string; done: boolean }>(show.helpers).map((h, i) => (
          <li key={i} className="flex gap-2">
            <span className="flex h-5 w-4 shrink-0 items-center justify-center text-muted-foreground">
              {h.done ? dot : <MatrixLoader size="sm" variant="twinkle" />}
            </span>
            <span className="min-w-0">
              <span className="line-clamp-2 break-words">{h.task}</span>
              <span className="block truncate text-xs text-muted-foreground">{h.line}</span>
            </span>
          </li>
        ))}
      </ul>
    );
  if (list(show.plan).length)
    out.push(
      <ul key="l" className="list-inside list-disc text-sm text-muted-foreground">
        {list<{ title: string }>(show.plan).map((p, i) => (
          <li key={i} className="break-words">{p.title}</li>
        ))}
      </ul>
    );
  if (list(show.files).length)
    out.push(
      <p key="f" className="break-words text-xs text-muted-foreground">
        Changed: {list<string>(show.files).slice(0, 12).join(", ")}
        {list(show.files).length > 12 && ` and ${list(show.files).length - 12} more`}
      </p>
    );
  if (show.answer) out.push(<Mono key="w" className="whitespace-pre-wrap">{String(show.answer)}</Mono>);
  if (show.found === 0) out.push(<p key="n" className="text-sm text-muted-foreground">Nothing was found.</p>);
  if (show.note) out.push(<p key="m" className="text-sm text-muted-foreground">{String(show.note)}</p>);
  return out.length ? <div className="flex flex-col gap-2 pt-2">{out}</div> : null;
}

function Picture({ path, version, name }: { path: string; version: string; name: string }) {
  const { url, failed } = usePicture(path, version);
  if (failed) return null;
  return url ? (
    <img src={url} alt={name} className="max-h-60 max-w-full rounded-lg border border-border bg-white" />
  ) : (
    <span className="flex h-32 w-48 items-center justify-center rounded-lg border border-border">
      <MatrixLoader />
    </span>
  );
}

const hasDetail = (item: Extract<Item, { kind: "step" }>) => {
  const show = { ...(item.live?.facts ?? {}), ...(item.done?.show ?? {}) } as Record<string, unknown>;
  return (
    !!item.done?.error || !!show.command || !!show.diff || !!show.note || !!show.answer || show.found === 0 ||
    ["pictures", "sources", "answers", "helpers", "plan"].some((k) => Array.isArray(show[k]) && (show[k] as unknown[]).length > 0)
  );
};

function Step({
  item,
  last,
  session,
  sources,
  working,
  onSource,
}: {
  item: Extract<Item, { kind: "step" }>;
  last: boolean;
  session: string;
  sources: SourceRef[];
  working: boolean;
  onSource: (n: number) => void;
}) {
  const running = !item.done && working;
  const [open, setOpen] = React.useState(false);
  const now = useNow(running);
  const Icon = ICONS[item.name] ?? FileIcon;
  const title = titleOf(item.name, item.label, item.done);
  const show = item.done?.show ?? {};
  const pictures = Array.isArray(show.pictures) ? (show.pictures as string[]) : [];
  const thumb =
    pictures.length > 0
      ? workPath(session, pictures[0])
      : show.kind === "picture" && show.file_id
        ? `/v1/agent/files/${show.file_id}/content?preview=true`
        : null;
  const more = hasDetail(item);
  const service = typeof show.service === "string" ? show.service : null;
  const changed = item.name === "change_file" && typeof show.added === "number";
  const seconds = item.live?.since ? now / 1000 - item.live.since : 0;
  return (
    <Row mark={running ? <MatrixLoader variant="twinkle" /> : service ? <ServiceMark name={service} /> : <Icon className="size-[18px]" strokeWidth={1.75} />} last={last}>
      <button
        type="button"
        disabled={!more}
        aria-expanded={more ? open : undefined}
        onClick={() => setOpen(!open)}
        className="group flex w-full min-w-0 items-start gap-2 text-left text-[15px] leading-6 enabled:cursor-pointer"
      >
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 break-words font-semibold">
            {running ? <TextShimmer loader={false}>{title}</TextShimmer> : title}
          </span>
          {running && (item.live?.line || seconds >= 3) && (
            <span className="flex gap-2 text-sm font-normal text-muted-foreground">
              {item.live?.line && <span className="min-w-0 truncate">{item.live.line}</span>}
              {seconds >= 3 && <span className="shrink-0 tabular-nums">{formatTime(seconds)}</span>}
            </span>
          )}
          {item.done?.error && !open && (
            <span className="line-clamp-1 break-all text-sm font-normal text-muted-foreground">
              Did not work, it goes on another way
            </span>
          )}
        </span>
        {changed && (
          <span className="shrink-0 text-sm tabular-nums">
            <span className="text-success">+{String(show.added)}</span>{" "}
            <span className="text-destructive">-{String(show.removed)}</span>
          </span>
        )}
        {thumb && <Thumb path={thumb} version={String(item.done?.id)} />}
        {more && (
          <ChevronRight
            aria-hidden
            className={cn(
              "mt-1 size-4 shrink-0 text-muted-foreground transition-transform duration-200 group-hover:text-foreground",
              open && "rotate-90"
            )}
          />
        )}
      </button>
      {/* An article can be watched while it is being written. */}
      {running && typeof item.live?.facts?.document_id === "string" && (
        <Option look="line" href={`/article-writer/${item.live.facts.document_id}`} className="mt-2">Open the article</Option>
      )}
      {more && (
        <Fold open={open}>
          <Detail item={item} session={session} sources={sources} onSource={onSource} />
        </Fold>
      )}
    </Row>
  );
}

/** One word after another while nothing else can be shown. */
function Verb({ since, instead }: { since: number; instead?: string }) {
  const now = useNow(true);
  const [at, setAt] = React.useState(() => Math.floor(Math.random() * VERBS.length));
  React.useEffect(() => {
    const timer = setInterval(
      () => setAt((i) => (i + 1 + Math.floor(Math.random() * (VERBS.length - 1))) % VERBS.length),
      3200
    );
    return () => clearInterval(timer);
  }, []);
  const seconds = (now - since) / 1000;
  return (
    <div className="flex items-center gap-3 text-[15px] leading-6">
      <span className="flex h-6 w-5 shrink-0 items-center justify-center text-muted-foreground">
        <MatrixLoader variant="twinkle" />
      </span>
      <span role="status" className="sr-only">{instead ?? "Working"}</span>
      <span aria-hidden key={instead ?? at} className="ag-swap">
        <TextShimmer loader={false}>{instead ?? VERBS[at]}</TextShimmer>
      </span>
      {seconds >= 3 && (
        <span className="shrink-0 text-sm tabular-nums text-muted-foreground">{formatTime(seconds)}</span>
      )}
    </div>
  );
}

export const Trail = React.memo(function Trail({
  turn,
  session,
  sources,
  thoughts,
  writing,
  waiting,
  compacting,
  onSource,
}: {
  turn: Turn;
  session: string;
  sources: SourceRef[];
  /** Not saved yet: what the model is thinking right now. */
  thoughts: string;
  /** The answer is appearing below. */
  writing: boolean;
  /** Nothing moves until the user answers. */
  waiting: boolean;
  /** The older part of the chat is being made into notes. */
  compacting: boolean;
  onSource: (n: number) => void;
}) {
  const busy = turn.live && !waiting;
  // Open while it works, folded once there is an answer, unless the user
  // decided otherwise.
  const [chosen, setChosen] = React.useState<boolean | null>(null);
  const over = !!turn.final && !turn.live;
  const open = chosen ?? !over;
  const steps = turn.items.filter((i) => i.kind === "step").length;
  const running = turn.items.some((i) => i.kind === "step" && !i.done);
  const since = React.useMemo(() => Date.now(), [turn.items.length, busy]);
  const spent =
    turn.user && turn.end ? (Date.parse(turn.end) - Date.parse(turn.user.at)) / 1000 : null;
  const count = turn.items.length + (thoughts ? 1 : 0);

  return (
    <div className="flex flex-col">
      {over && count > 0 && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setChosen(!open)}
          className="flex w-fit max-w-full cursor-pointer items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
        >
          <span className="truncate">
            {steps === 0 ? "Thought" : `${steps} ${steps === 1 ? "step" : "steps"}`}
            {spent !== null && (steps === 0 ? ` for ${formatTime(spent)}` : ` in ${formatTime(spent)}`)}
          </span>
          <ChevronRight
            aria-hidden
            className={cn("size-4 shrink-0 transition-transform duration-200", open && "rotate-90")}
          />
        </button>
      )}
      <Fold open={open && count > 0}>
        <ul className={cn("flex flex-col", over && "pt-3")}>
          {turn.items.map((item, i) => {
            const last = i === count - 1 && !(busy && !running && !writing);
            if (item.kind === "thought") return <Thought key={item.key} text={item.text} last={last} />;
            if (item.kind === "words")
              return (
                <Row key={item.key} mark={dot} last={last}>
                  <Markdown text={item.text} sources={sources} onSource={onSource} className="text-[15px]" />
                </Row>
              );
            return (
              <Step
                key={item.key}
                item={item}
                last={last}
                session={session}
                sources={sources}
                working={busy}
                onSource={onSource}
              />
            );
          })}
          {thoughts && <Thought text={thoughts} last={!busy || running || writing} live />}
        </ul>
      </Fold>
      {busy && !running && !writing && (
        <div className={cn(count > 0 && "pt-3.5")}>
          <Verb since={since} instead={compacting ? "Compacting the older part of this chat" : undefined} />
        </div>
      )}
    </div>
  );
});
