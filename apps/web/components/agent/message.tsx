"use client";

import * as React from "react";
import { Check, ChevronRight, CircleStop, Copy, Pencil, RotateCcw, Split, Volume2 } from "lucide-react";
import { fileIcon } from "@/components/agent/composer";
import { Markdown } from "@/components/agent/markdown";
import { Option } from "@/components/agent/option";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import {
  formatSize, formatTokens, saveFile, useAgo, usePicture, type Compaction, type FileRef,
} from "@/lib/agent";
import { apiFetch } from "@/lib/api";
import { readAloud, stopReading, stopReadingOf, useReading } from "@/lib/speak";
import { cn } from "@/lib/utils";

/* What a message looks like, and what can be done with it. */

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

/** A small button that says what it does, and what follows from it. */
function Act({
  label,
  note,
  busy,
  ...rest
}: { label: string; note?: string; busy?: boolean } & React.ComponentProps<"button">) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          {...rest}
          className="flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-muted-foreground outline-none transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-50 [&_svg]:size-4 [@media(hover:none)]:size-8"
        >
          {busy ? <MatrixLoader /> : rest.children}
        </button>
      </TooltipTrigger>
      <TooltipContent
        side="top"
        collisionPadding={12}
        className="max-w-[17rem] rounded-xl border border-border bg-popover px-3 py-2 text-popover-foreground shadow-md"
      >
        <p className="text-sm font-medium">{label}</p>
        {note && <p className="mt-0.5 text-[13px] leading-[18px] text-muted-foreground">{note}</p>}
      </TooltipContent>
    </Tooltip>
  );
}

function CopyAct({ text, label }: { text: string; label: string }) {
  const [done, setDone] = React.useState(false);
  return (
    <Act
      label={done ? "Copied" : label}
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
    </Act>
  );
}

function Time({ at }: { at: string }) {
  const { ago, exact } = useAgo(at);
  return (
    <time dateTime={at} title={exact} className="whitespace-nowrap px-1 text-[13px] text-muted-foreground">{ago}</time>
  );
}

export interface OwnActions {
  onRewind: () => void;
  onEdit: (text: string) => void;
  /** Not for a chat that is not kept. */
  onFork?: () => Promise<void>;
}

/** What the user wrote. Time and actions show when the pointer is on it, and
 * always where there is no pointer. */
export function Said({
  text,
  files,
  note,
  at,
  actions,
}: {
  text: string;
  files: FileRef[];
  note?: string;
  at?: string;
  actions?: OwnActions;
}) {
  const [open, setOpen] = React.useState(false);
  const [draft, setDraft] = React.useState<string | null>(null);
  const [forking, setForking] = React.useState(false);
  const area = React.useRef<HTMLTextAreaElement>(null);
  const editing = draft !== null;
  const long = text.length > 1400 || text.split("\n").length > 14;

  React.useEffect(() => {
    if (!editing) return;
    const el = area.current;
    el?.focus();
    el?.setSelectionRange(el.value.length, el.value.length);
  }, [editing]);
  React.useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, window.innerHeight * 0.5)}px`;
  }, [draft]);

  const can = editing && (draft.trim() !== "" || files.length > 0) && draft.trim() !== text.trim();
  function save() {
    if (!can) return;
    actions?.onEdit(draft!.trim());
    setDraft(null);
  }

  return (
    <div className="group/said flex flex-col items-end gap-2">
      {files.length > 0 && (
        <div className="flex max-w-full flex-wrap justify-end gap-2">
          {files.map((f) => <Attached key={f.id} file={f} />)}
        </div>
      )}
      {editing ? (
        <div className="w-full rounded-3xl border border-muted-foreground/45 bg-card p-2 sm:max-w-[92%]">
          <textarea
            ref={area}
            value={draft}
            rows={1}
            aria-label="Edit your message"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") return setDraft(null);
              if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
              if (window.matchMedia("(pointer: coarse)").matches) return;
              e.preventDefault();
              save();
            }}
            className="block w-full resize-none bg-transparent px-2.5 py-1.5 text-base leading-7 outline-none"
          />
          <div className="flex justify-end gap-2 pt-1">
            <Option onClick={() => setDraft(null)}>Cancel</Option>
            <Option look="main" disabled={!can} onClick={save}>Save and send</Option>
          </div>
        </div>
      ) : (
        text && (
          <div className="max-w-[88%] rounded-3xl bg-muted px-4 py-2.5 sm:max-w-[80%]">
            <p className={cn("whitespace-pre-wrap break-words leading-7 [overflow-wrap:anywhere]", long && !open && "line-clamp-[12]")}>{text}</p>
            {long && (
              <button type="button" onClick={() => setOpen(!open)} className="mt-1 cursor-pointer text-sm text-muted-foreground hover:text-foreground">
                {open ? "Show less" : "Show all"}
              </button>
            )}
          </div>
        )
      )}
      {note && <p className="pr-1 text-xs text-muted-foreground">{note}</p>}
      {at && actions && !editing && (
        <TooltipProvider delayDuration={250} disableHoverableContent>
          <div className="-mb-5 -mt-1 flex h-7 items-center opacity-0 transition-opacity duration-150 focus-within:opacity-100 group-hover/said:opacity-100 [@media(hover:none)]:h-8 [@media(hover:none)]:opacity-100">
            <Time at={at} />
            {actions.onFork && (
              <Act
                label="Fork from here"
                note="Starts a new chat from this point. This one stays as it is."
                busy={forking}
                disabled={forking}
                onClick={async () => {
                  setForking(true);
                  await actions.onFork!();
                  setForking(false);
                }}
              >
                <Split className="rotate-90" />
              </Act>
            )}
            <Act
              label="Rewind to here"
              note="Stops the agent and takes this message and everything after it out of the chat. Files and articles it made stay."
              onClick={actions.onRewind}
            >
              <RotateCcw />
            </Act>
            <Act
              label="Edit"
              note="Saving stops the agent, sends this as your newest message, and goes on from here."
              onClick={() => setDraft(text)}
            >
              <Pencil />
            </Act>
            {text && <CopyAct text={text} label="Copy" />}
          </div>
        </TooltipProvider>
      )}
    </div>
  );
}

/** Under an answer: when it came, copy, read aloud. */
export function AnswerActions({ id, text, at, onProblem }: { id: string; text: string; at: string; onProblem: (text: string) => void }) {
  const { on, able } = useReading(id);
  // An answer that leaves the screen for good is not read on.
  React.useEffect(() => () => stopReadingOf(id), [id]);
  return (
    <TooltipProvider delayDuration={250} disableHoverableContent>
      <div className="-ml-1.5 -mt-3 flex h-8 items-center">
        <CopyAct text={text} label="Copy the answer" />
        {able && (
          <Act
            label={on ? "Stop reading" : "Read aloud"}
            aria-pressed={on}
            onClick={() => (on ? stopReading() : readAloud(id, text, onProblem))}
          >
            {on ? <CircleStop /> : <Volume2 />}
          </Act>
        )}
        <Time at={at} />
      </div>
    </TooltipProvider>
  );
}

/** The headings of the notes stand on lines of their own. */
const asPage = (notes: string) => notes.replace(/\n?^([A-Z][A-Z ]{2,}[^:\n]{0,40}):[ \t]*/gm, "\n\n**$1**\n\n");

/** Where the older part of the chat was made into notes for the model. */
export function Compacted({ session, entry }: { session: string; entry: Compaction }) {
  const [open, setOpen] = React.useState(false);
  const [notes, setNotes] = React.useState<string | null>(null);
  const [failed, setFailed] = React.useState(false);
  function toggle() {
    setOpen(!open);
    if (open || notes !== null) return;
    setFailed(false);
    apiFetch<{ summary: string }>(`/v1/agent/sessions/${session}/compactions/${entry.at}`).then(
      (got) => setNotes(got.summary),
      () => setFailed(true)
    );
  }
  return (
    <div className="mt-2 flex flex-col gap-3">
      <div className="flex items-center gap-3 text-[13px] text-muted-foreground">
        <span aria-hidden className="h-px min-w-4 flex-1 bg-border" />
        <button
          type="button"
          aria-expanded={open}
          onClick={toggle}
          className="flex min-w-0 cursor-pointer items-center gap-1 text-left hover:text-foreground"
        >
          <span>
            Chat compacted, {formatTokens(entry.before)} to {formatTokens(entry.after)} tokens
          </span>
          <ChevronRight aria-hidden className={cn("size-4 shrink-0 transition-transform duration-200", open && "rotate-90")} />
        </button>
        <span aria-hidden className="h-px min-w-4 flex-1 bg-border" />
      </div>
      {open && (
        <div className="ag-in max-h-96 overflow-y-auto rounded-2xl border border-border bg-card p-4 text-sm">
          <p className="mb-3 text-muted-foreground">
            The chat had filled the memory of the model. These notes took the place of its older part, and the agent goes on with them. You still see every message.
          </p>
          {notes !== null ? (
            <Markdown text={asPage(notes)} sources={[]} onSource={() => undefined} className="text-sm" />
          ) : failed ? (
            <p>The notes could not be loaded. Close this and open it again.</p>
          ) : (
            <MatrixLoader label="Loading the notes" />
          )}
        </div>
      )}
    </div>
  );
}
