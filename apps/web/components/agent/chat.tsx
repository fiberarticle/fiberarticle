"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  ArrowDown, Check, Copy, Folder, Library, MessageCircleDashed, MoreHorizontal, Search, Trash2,
} from "lucide-react";
import { Approval, Plan, Questions } from "@/components/agent/cards";
import { Composer, fileIcon, useUploads, type ComposerHandle } from "@/components/agent/composer";
import { Markdown } from "@/components/agent/markdown";
import { ContextMeter, EffortPicker } from "@/components/agent/meters";
import { Panel, ResultCard, type View } from "@/components/agent/results";
import { Trail } from "@/components/agent/trail";
import { resultsOf, toTurns, type Turn } from "@/components/agent/turns";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Loading, MatrixLoader } from "@/components/ui/matrix-loader";
import { apiFetch } from "@/lib/api";
import {
  followChat, formatSize, saveFile, usePicture, type AgentAbout, type AgentEvent, type AgentMessage, type AgentSession,
  type Effort, type FileRef, type LiveStep, type OpenRequest, type Permission, type SourceRef,
} from "@/lib/agent";
import { cn } from "@/lib/utils";

interface Chat {
  /** Whether the first news has come. */
  here: boolean;
  gone: boolean;
  session: AgentSession | null;
  messages: AgentMessage[];
  requests: OpenRequest[];
  sources: SourceRef[];
  text: string;
  thoughts: string;
  steps: LiveStep[];
}

const EMPTY: Chat = {
  here: false, gone: false, session: null, messages: [], requests: [], sources: [], text: "", thoughts: "", steps: [],
};

function follow(chat: Chat, event: AgentEvent | { type: "reset" } | { type: "session"; session: AgentSession }): Chat {
  switch (event.type) {
    case "reset":
      return EMPTY;
    case "session":
      return { ...chat, session: event.session };
    case "messages": {
      const hidden = new Set(event.hidden);
      const known = new Set(chat.messages.map((m) => m.id));
      const fresh = event.messages.filter((m) => !known.has(m.id));
      const done = new Set(fresh.flatMap((m) => (m.role === "tool" ? [m.call_id] : [])));
      const said = fresh.some((m) => m.role === "assistant");
      return {
        ...chat,
        here: true,
        session: event.session,
        messages:
          fresh.length || hidden.size ? [...chat.messages, ...fresh].filter((m) => !hidden.has(m.id)) : chat.messages,
        requests: event.requests,
        sources: event.sources.length === chat.sources.length ? chat.sources : event.sources,
        text: said ? "" : chat.text,
        thoughts: said ? "" : chat.thoughts,
        steps: done.size ? chat.steps.filter((s) => !done.has(s.id)) : chat.steps,
      };
    }
    case "live":
      return { ...chat, text: event.text, thoughts: event.thoughts, steps: event.steps };
    case "text":
      return { ...chat, text: chat.text + event.text };
    case "thought":
      return { ...chat, thoughts: chat.thoughts + event.text };
    case "step":
      return { ...chat, steps: [...chat.steps.filter((s) => s.id !== event.id), event] };
    case "progress":
      return {
        ...chat,
        steps: chat.steps.some((s) => s.id === event.id)
          ? chat.steps.map((s) => (s.id === event.id ? { ...s, line: event.line, facts: event.facts } : s))
          : [...chat.steps, event],
      };
    case "gone":
      return { ...chat, gone: true };
  }
}

const TEMPORARY = "fa:agent-temporary";
let openTemporary: string | null = null;

export function AgentChat({ firstName }: { firstName: string }) {
  const pathname = usePathname();
  const router = useRouter();
  const id = pathname.split("/")[2] ?? null;

  const [about, setAbout] = React.useState<AgentAbout | null>(null);
  const [chat, tell] = React.useReducer(follow, EMPTY);
  const [linked, setLinked] = React.useState(true);
  const [text, setText] = React.useState("");
  const [problem, setProblem] = React.useState<string | null>(null);
  const [sending, setSending] = React.useState<{ text: string; files: FileRef[]; after: number } | null>(null);
  const [stopping, setStopping] = React.useState(false);
  const [view, setView] = React.useState<View | null>(null);
  // For a chat that has not begun.
  const [temporary, setTemporary] = React.useState(false);
  const [skill, setSkill] = React.useState<string | null>(null);
  const [effort, setEffort] = React.useState<Effort | null>(null);
  const [permission, setPermission] = React.useState<Permission>("ask");

  const files = useUploads(about, setProblem);
  const composer = React.useRef<ComposerHandle>(null);
  const scroller = React.useRef<HTMLDivElement>(null);
  const [away, setAway] = React.useState(false);

  const { session } = chat;
  const working = session?.status === "working";
  const waiting = session?.status === "waiting" && chat.requests.length > 0;

  React.useEffect(() => {
    apiFetch<AgentAbout>("/v1/agent/about").then(setAbout, (e) =>
      setProblem(e instanceof Error ? e.message : "The agent could not be reached. Load the page again.")
    );
  }, []);

  React.useEffect(() => {
    tell({ type: "reset" });
    setView(null);
    setLinked(true);
    setAway(false);
    setStopping(false);
    if (!id) {
      setSending(null);
      return;
    }
    let slow: ReturnType<typeof setTimeout> | undefined;
    const stop = followChat(id, tell, (up) => {
      clearTimeout(slow);
      // A short break is not worth a word.
      if (up) setLinked(true);
      else slow = setTimeout(() => setLinked(false), 2500);
    });
    return () => {
      clearTimeout(slow);
      stop();
    };
  }, [id]);

  // Leaving a temporary chat inside the app deletes it. Loading the page
  // again does not, and the server clears what is left after a day.
  React.useEffect(() => {
    openTemporary = session?.temporary ? id : null;
  }, [id, session?.temporary]);
  React.useEffect(
    () => () => {
      const left = openTemporary;
      if (!left || left !== id) return;
      setTimeout(() => {
        if (window.location.pathname !== `/agent/${left}`)
          apiFetch(`/v1/agent/sessions/${left}`, { method: "DELETE" }).catch(() => undefined);
      }, 300);
    },
    [id]
  );

  // The message is shown at once, and replaced by the saved one.
  const newest = chat.messages.reduce((n, m) => (m.role === "user" ? m.id : n), 0);
  React.useEffect(() => {
    if (sending && newest > sending.after) setSending(null);
  }, [sending, newest]);
  React.useEffect(() => {
    if (!working) setStopping(false);
  }, [working]);

  const turns = React.useMemo(
    () => toTurns(chat.messages, chat.steps, working),
    [chat.messages, chat.steps, working]
  );

  // Stay at the newest words unless the user has scrolled up to read.
  const stick = React.useRef(true);
  React.useLayoutEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  });
  React.useEffect(() => {
    const el = scroller.current;
    const inner = el?.firstElementChild;
    if (!el || !inner) return;
    // Pictures and opened steps change the height later.
    const watch = new ResizeObserver(() => {
      if (stick.current) el.scrollTop = el.scrollHeight;
    });
    watch.observe(inner);
    return () => watch.disconnect();
  }, [id, chat.here]);
  function onScroll(e: React.UIEvent<HTMLDivElement>) {
    const el = e.currentTarget;
    const far = el.scrollHeight - el.scrollTop - el.clientHeight;
    stick.current = far < 60;
    setAway(far > 300);
  }

  async function send() {
    const words = text.trim();
    const taken = files.uploads;
    const refs = taken.map((u) => ({ id: u.id!, name: u.file.name, kind: u.file.type, size: u.file.size }));
    setProblem(null);
    setSending({ text: words, files: refs, after: newest });
    setText("");
    files.clear();
    stick.current = true;
    const body = { text: words, file_ids: refs.map((f) => f.id) };
    try {
      if (id) {
        await apiFetch(`/v1/agent/sessions/${id}/messages`, { method: "POST", body: JSON.stringify(body) });
      } else {
        const made = await apiFetch<AgentSession>("/v1/agent/sessions", {
          method: "POST",
          body: JSON.stringify({ ...body, skill, effort, permission, temporary }),
        });
        setSkill(null);
        // The same page goes on with the new address.
        if (window.location.pathname === "/agent") window.history.pushState(null, "", `/agent/${made.id}`);
      }
    } catch (e) {
      setSending(null);
      setText((now) => now || words);
      files.restore((now) => [...taken, ...now]);
      setProblem(e instanceof Error ? e.message : "The message was not sent. Try again.");
    }
  }

  async function act(path: string, body?: unknown, method = "POST") {
    setProblem(null);
    try {
      await apiFetch(`/v1/agent/sessions/${id}${path}`, { method, ...(body ? { body: JSON.stringify(body) } : {}) });
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "That did not work. Try again.");
    }
  }

  async function change(values: { permission?: Permission; effort?: Effort | "auto" }) {
    try {
      const next = await apiFetch<AgentSession>(`/v1/agent/sessions/${id}`, {
        method: "PATCH",
        body: JSON.stringify(values),
      });
      tell({ type: "session", session: next });
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "That did not work. Try again.");
    }
  }

  const openSource = React.useCallback((n: number) => setView({ kind: "sources", n }), []);
  const closePanel = React.useCallback(() => setView(null), []);

  const model = about && "name" in about.model ? about.model : null;
  const noModel = about && "problem" in about.model ? about.model.problem : null;
  const request = chat.requests[0];
  const nowEffort = session ? session.effort : effort;
  const lastMessage = chat.messages[chat.messages.length - 1];

  const box = (
    <Composer
      ref={composer}
      about={about}
      text={text}
      onText={setText}
      files={files}
      working={working || (!!id && !!sending && !session)}
      sending={!!sending}
      stopping={stopping}
      placeholder={
        working ? "Queue a message" : waiting ? "Write something instead" : id ? "Reply" : "Ask for anything"
      }
      skill={id ? null : skill}
      onSkill={id ? null : setSkill}
      permission={session?.permission ?? permission}
      onPermission={(value) => (id ? void change({ permission: value }) : setPermission(value))}
      onSend={send}
      onStop={() => {
        setStopping(true);
        void act("/stop").then(() => setStopping(false));
      }}
      onProblem={setProblem}
    >
      {model && (
        <EffortPicker
          levels={model.levels}
          value={nowEffort}
          onChange={(value) => (id ? void change({ effort: value ?? "auto" }) : setEffort(value))}
        />
      )}
      {id && chat.here && <ContextMeter session={id} stamp={`${lastMessage?.id ?? 0}-${session?.status}`} />}
    </Composer>
  );

  const warnings = (
    <>
      {problem && (
        <div className="ag-in">
          <Callout tone="error">{problem}</Callout>
        </div>
      )}
      {noModel && (
        <Callout tone="info">
          {noModel}{" "}
          <Link href={`${pathname}?settings=llm`} className="underline underline-offset-4">Open settings</Link>
        </Callout>
      )}
    </>
  );
  const below = (
    <p className="truncate text-center text-xs text-muted-foreground">
      {model ? `${model.mode === "fiberarticle_ai" ? "Fiberarticle AI" : model.name} can make mistakes. Check what matters.` : " "}
    </p>
  );

  // The panel of the app has its own padding and scroll bar; a chat fills it
  // and scrolls inside.
  const frame =
    // What people write here is not for our analytics or session replays.
    "ph-no-capture -mx-4 -my-6 flex h-[calc(100svh-3.5rem-1px)] min-w-0 overflow-hidden sm:-mx-6 sm:-my-8 md:h-[calc(100svh-1px)]";

  if (!id)
    return (
      <div className={frame} {...dropZone(files.add)}>
        <div className="flex min-w-0 flex-1 flex-col overflow-y-auto">
          <div className="flex h-14 shrink-0 items-center justify-end px-3">
            <Button
              variant="ghost"
              size="sm"
              aria-pressed={temporary}
              onClick={() => setTemporary(!temporary)}
              className={cn(temporary && "bg-accent")}
            >
              <MessageCircleDashed /> Temporary chat
            </Button>
          </div>
          <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 pb-10 pt-[7svh] sm:px-6 md:pt-[13svh]">
            <h1 className="text-balance break-words text-center text-3xl font-medium tracking-tight sm:text-4xl">
              {temporary ? "This chat will not be kept" : `What should we do today, ${firstName}?`}
            </h1>
            {temporary && (
              <p className="mx-auto mt-3 max-w-md text-balance text-center text-muted-foreground">
                It stays out of your history and memory, and is deleted when you leave it.
              </p>
            )}
            <div className="mt-8 flex flex-col gap-2.5">
              {warnings}
              {box}
              {below}
            </div>
            {!temporary && <Recent />}
          </div>
        </div>
      </div>
    );

  return (
    <div className={frame} {...dropZone(files.add)}>
      <div className="relative flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-1 pl-4 pr-2 sm:pl-6">
          <p className="flex min-w-0 flex-1 items-center gap-2 font-medium">
            {session?.temporary && <MessageCircleDashed className="size-4 shrink-0 text-muted-foreground" />}
            <span className="truncate">{session?.title}</span>
          </p>
          {chat.sources.length > 0 && (
            <Button variant="ghost" size="sm" onClick={() => setView({ kind: "sources" })}>
              <Library /> <span className="max-sm:sr-only">Sources</span> {chat.sources.length}
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="More about this chat"><MoreHorizontal /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => setView({ kind: "files" })}><Folder /> Files it made</DropdownMenuItem>
              <DropdownMenuItem
                className="text-destructive [&_svg]:text-destructive"
                onSelect={() => {
                  if (window.confirm("Delete this chat with everything in it? This cannot be undone."))
                    void act("", undefined, "DELETE").then(() => router.push("/agent"));
                }}
              >
                <Trash2 /> Delete chat
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </header>

        <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden">
          <div className="mx-auto flex w-full max-w-3xl flex-col gap-7 px-4 pb-8 pt-2 sm:px-6">
            {chat.gone ? (
              <p className="py-20 text-center text-muted-foreground">
                This chat was deleted. <Link href="/agent" className="text-foreground underline underline-offset-4">Start a new one</Link>
              </p>
            ) : !chat.here && !sending ? (
              <Loading label="Opening the chat" className="min-h-[50svh]" />
            ) : null}
            {turns.map((turn, i) => (
              <TurnView
                key={turn.key}
                turn={turn}
                last={i === turns.length - 1}
                chat={chat}
                waiting={waiting}
                onSource={openSource}
                onOpen={setView}
                onAgain={() => act("/again")}
              />
            ))}
            {sending && (
              <div className="flex flex-col gap-5">
                <Said text={sending.text} files={sending.files} note={id && turns.length ? "Sending" : undefined} />
                {(!id || !turns.length) && (
                  <span className="flex h-6 items-center pl-0.5 text-muted-foreground"><MatrixLoader variant="twinkle" label="Starting" /></span>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="relative mx-auto flex w-full max-w-3xl shrink-0 flex-col gap-2 px-3 pb-3 sm:px-6">
          {away && (
            <button
              type="button"
              aria-label="To the newest message"
              onClick={() => {
                stick.current = true;
                scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
              }}
              className="ag-in absolute -top-12 left-1/2 flex size-9 -translate-x-1/2 cursor-pointer items-center justify-center rounded-full border border-border bg-popover shadow-sm"
            >
              <ArrowDown className="size-[18px]" />
            </button>
          )}
          {!linked && !chat.gone && (
            <p role="status" className="flex items-center justify-center gap-2 text-sm text-muted-foreground">
              <MatrixLoader /> The connection broke, connecting again
            </p>
          )}
          {warnings}
          {session && session.plan.length > 0 && (working || waiting) && <Plan steps={session.plan} working={working} />}
          {request?.kind === "question" && (
            <Questions
              key={request.call_id}
              questions={request.questions}
              onAnswer={(answers) => act("/answer", { call_id: request.call_id, answers })}
              onSkip={() => act("/answer", { call_id: request.call_id, skip: true })}
              onWrite={() => composer.current?.focus()}
            />
          )}
          {request?.kind === "approval" && (
            <Approval key={request.call_id} request={request} onAnswer={(allow) => act("/answer", { call_id: request.call_id, allow })} />
          )}
          {!chat.gone && box}
          {!chat.gone && below}
        </div>
      </div>
      {view && <Panel view={view} session={id} sources={chat.sources} onOpen={setView} onClose={closePanel} />}
    </div>
  );
}

/** Files can be dropped anywhere on the chat. */
function dropZone(add: (files: File[]) => void) {
  return {
    onDragOver: (e: React.DragEvent) => {
      if (e.dataTransfer.types.includes("Files")) e.preventDefault();
    },
    onDrop: (e: React.DragEvent) => {
      const dropped = Array.from(e.dataTransfer.files);
      if (!dropped.length) return;
      e.preventDefault();
      add(dropped);
    },
  };
}

function Attached({ file }: { file: FileRef }) {
  const picture = /^image(\/|$)|picture/.test(file.kind) && file.size < 60_000_000;
  const { url } = usePicture(picture ? `/v1/agent/files/${file.id}/content?preview=true` : null);
  const Icon = fileIcon(file.kind);
  const save = () => saveFile(`/v1/agent/files/${file.id}/content`, file.name).catch(() => undefined);
  if (url)
    return (
      <button type="button" onClick={save} aria-label={`Download ${file.name}`} className="cursor-pointer overflow-hidden rounded-xl border border-border">
        <img src={url} alt={file.name} className="size-24 object-cover sm:size-28" />
      </button>
    );
  return (
    <button type="button" onClick={save} aria-label={`Download ${file.name}`} className="flex h-14 w-52 max-w-full cursor-pointer items-center gap-2.5 rounded-xl border border-border bg-card p-2 text-left">
      <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-muted"><Icon className="size-5" strokeWidth={1.75} /></span>
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium">{file.name}</span>
        <span className="block text-xs text-muted-foreground">{formatSize(file.size)}</span>
      </span>
    </button>
  );
}

function Said({ text, files, note }: { text: string; files: FileRef[]; note?: string }) {
  const [open, setOpen] = React.useState(false);
  const long = text.length > 1400 || text.split("\n").length > 14;
  return (
    <div className="flex flex-col items-end gap-2">
      {files.length > 0 && (
        <div className="flex max-w-full flex-wrap justify-end gap-2">
          {files.map((f) => <Attached key={f.id} file={f} />)}
        </div>
      )}
      {text && (
        <div className="max-w-[88%] rounded-3xl bg-muted px-4 py-2.5 sm:max-w-[80%]">
          <p className={cn("whitespace-pre-wrap break-words leading-7 [overflow-wrap:anywhere]", long && !open && "line-clamp-[12]")}>{text}</p>
          {long && (
            <button type="button" onClick={() => setOpen(!open)} className="mt-1 cursor-pointer text-sm text-muted-foreground hover:text-foreground">
              {open ? "Show less" : "Show all"}
            </button>
          )}
        </div>
      )}
      {note && <p className="pr-1 text-xs text-muted-foreground">{note}</p>}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = React.useState(false);
  return (
    <Button
      size="icon-sm"
      variant="ghost"
      aria-label={done ? "Copied" : "Copy the answer"}
      onClick={() =>
        navigator.clipboard.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        }, () => undefined)
      }
    >
      <span className="grid place-items-center [&>svg]:col-start-1 [&>svg]:row-start-1 [&>svg]:transition-[opacity,scale] [&>svg]:duration-200">
        <Copy className={cn(done && "scale-50 opacity-0")} />
        <Check className={cn(!done && "scale-50 opacity-0")} />
      </span>
    </Button>
  );
}

function TurnView({
  turn,
  last,
  chat,
  waiting,
  onSource,
  onOpen,
  onAgain,
}: {
  turn: Turn;
  last: boolean;
  chat: Chat;
  waiting: boolean;
  onSource: (n: number) => void;
  onOpen: (view: View) => void;
  onAgain: () => Promise<void>;
}) {
  const [trying, setTrying] = React.useState(false);
  const session = chat.session!;
  const text = turn.live ? chat.text : "";
  const results = resultsOf(turn);
  const figures = results.filter((r) => r.show.as === "picture");
  const others = results.filter((r) => r.show.as !== "picture");
  const cards = (some: typeof results) => (
    <div className="flex min-w-0 flex-col gap-3">
      {some.map((r) => (
        <ResultCard key={r.key} show={r.show} session={session.id} version={String(r.at)} onOpen={onOpen} />
      ))}
    </div>
  );
  const final = turn.final;
  const over = !turn.live && !turn.queued;
  return (
    <section className="flex min-w-0 flex-col gap-5">
      {turn.user && <Said text={turn.user.text} files={turn.user.files} note={turn.queued ? "Waiting" : undefined} />}
      {(turn.items.length > 0 || turn.live) && (
        <Trail
          turn={turn}
          session={session.id}
          sources={chat.sources}
          thoughts={turn.live ? chat.thoughts : ""}
          writing={text !== ""}
          waiting={waiting && last}
          onSource={onSource}
        />
      )}
      {/* A figure is the answer itself, so it comes first. */}
      {figures.length > 0 && cards(figures)}
      {(turn.answer || text) && (
        <Markdown text={[turn.answer, text].filter(Boolean).join("\n\n")} sources={chat.sources} streaming={text !== ""} onSource={onSource} />
      )}
      {others.length > 0 && cards(others)}
      {final?.empty && !turn.answer && <p className="text-sm text-muted-foreground">The model gave no answer. Ask again, or choose another model in Settings.</p>}
      {final?.limit && <p className="text-sm text-muted-foreground">It stopped here because this message has used all its steps. Write "go on" to continue.</p>}
      {final?.stopped && <p className="text-sm text-muted-foreground">You stopped it here.</p>}
      {last && session.status === "failed" && (
        <Callout tone="error">
          <span className="block break-words">{session.error ?? "Something went wrong."}</span>
          <Button
            size="sm"
            variant="outline"
            className="mt-2"
            loading={trying}
            onClick={async () => {
              setTrying(true);
              await onAgain();
              setTrying(false);
            }}
          >
            Go on from here
          </Button>
        </Callout>
      )}
      {over && final && turn.answer && (
        <div className="-mt-3 flex items-center"><CopyButton text={turn.answer} /></div>
      )}
    </section>
  );
}

/** The last chats, with a search through everything ever written. */
function Recent() {
  const [all, setAll] = React.useState<AgentSession[] | null>(null);
  const [words, setWords] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [had, setHad] = React.useState(false);
  React.useEffect(() => {
    let gone = false;
    setBusy(true);
    const timer = setTimeout(() => {
      apiFetch<AgentSession[]>(`/v1/agent/sessions${words.trim() ? `?q=${encodeURIComponent(words.trim())}` : ""}`)
        .then((got) => {
          if (gone) return;
          setAll(got);
          if (got.length) setHad(true);
        })
        .catch(() => !gone && setAll((now) => now ?? []))
        .finally(() => !gone && setBusy(false));
    }, words ? 250 : 0);
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [words]);
  if (all === null) return <Loading label="Loading your chats" className="mt-10 h-24" />;
  if (!had) return null;
  return (
    <div className="mt-12">
      <label className="flex h-10 items-center gap-2.5 border-b border-border text-muted-foreground focus-within:border-muted-foreground/60">
        {busy && words ? <span className="flex size-4 items-center justify-center"><MatrixLoader /></span> : <Search className="size-4 shrink-0" />}
        <input
          value={words}
          onChange={(e) => setWords(e.target.value)}
          placeholder="Search your chats"
          aria-label="Search your chats"
          className="min-w-0 flex-1 bg-transparent text-base text-foreground outline-none placeholder:text-muted-foreground"
        />
      </label>
      <ul className="mt-2 flex flex-col">
        {all.slice(0, words ? 60 : 8).map((s) => (
          <li key={s.id}>
            <Link href={`/agent/${s.id}`} className="-mx-2 flex items-center gap-3 rounded-lg px-2 py-2 transition-colors hover:bg-accent">
              <span className="min-w-0 flex-1 truncate">{s.title}</span>
              {s.status === "working" && <MatrixLoader variant="twinkle" label="Working" className="text-muted-foreground" />}
              {s.status === "waiting" && <span className="shrink-0 text-sm text-primary">Needs your answer</span>}
              <time dateTime={s.updated_at} className="shrink-0 text-sm tabular-nums text-muted-foreground">
                {new Date(s.updated_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}
              </time>
            </Link>
          </li>
        ))}
        {all.length === 0 && <li className="py-3 text-sm text-muted-foreground">No chat has these words.</li>}
      </ul>
    </div>
  );
}
