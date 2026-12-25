"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import {
  ArrowUp, Blocks, Camera, Check, ChevronLeft, ChevronRight, FastForward, FileAudio, FileText, FileUp, FileVideo, Image as ImageIcon,
  Mic, Plug, Plus, Square, X,
} from "lucide-react";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { Option } from "@/components/agent/option";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  formatSize, formatTime, speechToText, uploadFile, type AgentAbout, type Permission, type Upload,
} from "@/lib/agent";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";

const round =
  "flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default";

/** Files on their way up. Three at a time, in pieces, each on its own. */
export function useUploads(about: AgentAbout | null, onProblem: (text: string) => void) {
  const [uploads, setUploads] = React.useState<Upload[]>([]);
  const running = React.useRef(new Map<string, AbortController>());
  const queue = React.useRef<Upload[]>([]);
  const piece = about?.piece ?? 8 * 1024 * 1024;

  const change = React.useCallback((key: string, values: Partial<Upload>) => {
    setUploads((all) => all.map((u) => (u.key === key ? { ...u, ...values } : u)));
  }, []);

  const pump = React.useCallback(() => {
    while (running.current.size < 3 && queue.current.length > 0) {
      const next = queue.current.shift()!;
      const stop = new AbortController();
      running.current.set(next.key, stop);
      uploadFile(next.file, piece, stop.signal, (values) => change(next.key, values))
        .then(() => change(next.key, { state: "ready" }))
        .catch((e) => {
          if (!stop.signal.aborted)
            change(next.key, { state: "failed", error: e instanceof Error ? e.message : "It could not be sent." });
        })
        .finally(() => {
          running.current.delete(next.key);
          pump();
        });
    }
  }, [change, piece]);

  function add(files: File[]) {
    const most = about?.files_at_once ?? 30;
    const limit = about?.limit ?? 1024 ** 3;
    const room = Math.max(0, most - uploads.length);
    const problems: string[] = [];
    const good = files.filter((f) => {
      if (f.size === 0) problems.push(`${f.name} is empty.`);
      else if (f.size > limit) problems.push(`${f.name} is larger than ${formatSize(limit)}.`);
      else return true;
      return false;
    });
    if (good.length > room) problems.push(`Up to ${most} files fit into one message, so ${good.length - room} were left out.`);
    const fresh = good.slice(0, room).map((file): Upload => ({
      key: crypto.randomUUID(), file, sent: 0, state: "sending",
      preview: /^image\/(png|jpeg|webp|gif|avif|bmp)$/.test(file.type) ? URL.createObjectURL(file) : undefined,
    }));
    setUploads((all) => [...all, ...fresh]);
    queue.current.push(...fresh);
    pump();
    if (problems.length) onProblem(problems.join(" "));
  }

  function remove(key: string) {
    const gone = uploads.find((u) => u.key === key);
    queue.current = queue.current.filter((u) => u.key !== key);
    running.current.get(key)?.abort();
    if (gone?.preview) URL.revokeObjectURL(gone.preview);
    if (gone?.id) apiFetch(`/v1/agent/files/${gone.id}`, { method: "DELETE" }).catch(() => undefined);
    setUploads((all) => all.filter((u) => u.key !== key));
  }

  /** They belong to a message now. */
  function clear() {
    uploads.forEach((u) => u.preview && setTimeout(() => URL.revokeObjectURL(u.preview!), 60_000));
    setUploads([]);
  }

  return { uploads, add, remove, clear, restore: setUploads };
}

export function fileIcon(kind: string) {
  if (/image|picture/.test(kind)) return ImageIcon;
  if (/audio|sound/.test(kind)) return FileAudio;
  if (/video/.test(kind)) return FileVideo;
  return FileText;
}

function Chip({ upload, onRemove }: { upload: Upload; onRemove: () => void }) {
  const { file, state } = upload;
  const Icon = fileIcon(file.type);
  const percent = Math.round((upload.sent / file.size) * 100);
  return (
    <li className={cn("ag-in relative flex h-14 w-52 max-w-full items-center gap-2.5 rounded-xl border bg-background p-2 pr-8", state === "failed" ? "border-destructive" : "border-border")}>
      <span className="relative flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-muted text-muted-foreground">
        {upload.preview ? <img src={upload.preview} alt="" className="size-full object-cover" /> : <Icon className="size-5" strokeWidth={1.75} />}
        {state === "sending" && (
          <span className="absolute inset-0 flex items-center justify-center bg-black/55 text-white">
            <MatrixLoader variant="scan" label={`Uploading ${file.name}`} />
          </span>
        )}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium" title={file.name}>{file.name}</span>
        <span className={cn("block truncate text-xs", state === "failed" ? "text-destructive" : "text-muted-foreground")} title={upload.error}>
          {state === "failed" ? upload.error : state === "sending" && file.size > 4_000_000 ? `${percent}% of ${formatSize(file.size)}` : formatSize(file.size)}
        </span>
      </span>
      <button
        type="button"
        aria-label={`Remove ${file.name}`}
        onClick={onRemove}
        className="absolute right-1.5 top-1.5 flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground hover:bg-accent hover:text-foreground"
      >
        <X className="size-3.5" />
      </button>
    </li>
  );
}

function MenuRow({
  icon: Icon,
  title,
  note,
  end,
  onClick,
}: {
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  title: string;
  note?: string;
  end?: React.ReactNode;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex w-full cursor-pointer items-center gap-3 rounded-xl px-3 py-2.5 text-left outline-none transition-colors hover:bg-accent focus-visible:bg-accent"
    >
      <Icon className="size-5 shrink-0" strokeWidth={1.75} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] leading-5">{title}</span>
        {note && <span className="block text-xs leading-4 text-muted-foreground">{note}</span>}
      </span>
      {end}
    </button>
  );
}

function PlusMenu({
  skills,
  permission,
  onFiles,
  onCamera,
  onSkill,
  onPermission,
}: {
  skills: AgentAbout["skills"];
  permission: Permission;
  onFiles: (kind: "photos" | "files") => void;
  onCamera: () => void;
  onSkill: ((name: string) => void) | null;
  onPermission: (value: Permission) => void;
}) {
  const router = useRouter();
  const [open, setOpen] = React.useState(false);
  const [page, setPage] = React.useState<"main" | "skills" | "permission">("main");
  const go = (action: () => void) => () => {
    setOpen(false);
    action();
  };
  return (
    <Popover
      open={open}
      onOpenChange={(now) => {
        setOpen(now);
        if (now) setPage("main");
      }}
    >
      <PopoverTrigger className={cn(round, "group bg-muted hover:bg-accent")} aria-label="Add files and more">
        <Plus className="size-5 transition-transform duration-300 ease-[cubic-bezier(0.34,1.25,0.64,1)] group-data-[state=open]:rotate-45" strokeWidth={1.75} />
      </PopoverTrigger>
      <PopoverContent side="top" align="start" collisionPadding={12} className="ag-menu w-64 rounded-3xl p-1.5">
        {page === "main" ? (
          <div key="main" className="ag-page">
            <MenuRow icon={Camera} title="Camera" onClick={go(onCamera)} />
            <MenuRow icon={ImageIcon} title="Photos" onClick={go(() => onFiles("photos"))} />
            <MenuRow icon={FileUp} title="Files" onClick={go(() => onFiles("files"))} />
            <div className="mx-3 my-1 h-px bg-border" />
            <MenuRow icon={Plug} title="Connectors" onClick={go(() => router.push("/connectors"))} />
            {onSkill && (
              <MenuRow icon={Blocks} title="Skills" onClick={() => setPage("skills")} end={<ChevronRight className="size-4 text-muted-foreground" />} />
            )}
            <MenuRow
              icon={FastForward} title="Permission" note={permission === "auto" ? "Auto" : "Ask first"}
              onClick={() => setPage("permission")} end={<ChevronRight className="size-4 text-muted-foreground" />}
            />
          </div>
        ) : (
          <div key={page} className="ag-page">
            <button
              type="button"
              onClick={() => setPage("main")}
              className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm text-muted-foreground hover:text-foreground"
            >
              <ChevronLeft className="size-4" /> {page === "skills" ? "Skills" : "Permission"}
            </button>
            {page === "skills" ? (
              <div className="max-h-[46svh] overflow-y-auto">
                {skills.map((s) => (
                  <MenuRow key={s.name} icon={Blocks} title={s.title} onClick={go(() => onSkill?.(s.name))} />
                ))}
              </div>
            ) : (
              (["ask", "auto"] as const).map((p) => (
                <MenuRow
                  key={p}
                  icon={p === "ask" ? Check : FastForward}
                  title={p === "ask" ? "Ask first" : "Auto"}
                  note={p === "ask" ? "Asks before it uses one of your research tasks" : "Does everything without asking"}
                  onClick={go(() => onPermission(p))}
                  end={permission === p ? <Check className="size-4 shrink-0" /> : undefined}
                />
              ))
            )}
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** A photo from the camera of a computer. Phones open their own camera. */
function CameraDialog({ onClose, onPhoto }: { onClose: () => void; onPhoto: (file: File) => void }) {
  const video = React.useRef<HTMLVideoElement>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [ready, setReady] = React.useState(false);
  React.useEffect(() => {
    let stream: MediaStream | undefined;
    let gone = false;
    (navigator.mediaDevices?.getUserMedia({ video: { width: { ideal: 1920 }, facingMode: "environment" } }) ??
      Promise.reject(new Error()))
      .then((got) => {
        stream = got;
        if (gone) return got.getTracks().forEach((t) => t.stop());
        if (video.current) video.current.srcObject = got;
      })
      .catch(() => !gone && setProblem("The camera could not be opened. Allow it for this page in your browser, or add a photo instead."));
    return () => {
      gone = true;
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);
  function take() {
    const from = video.current;
    if (!from) return;
    const page = document.createElement("canvas");
    page.width = from.videoWidth;
    page.height = from.videoHeight;
    page.getContext("2d")?.drawImage(from, 0, 0);
    page.toBlob((blob) => blob && onPhoto(new File([blob], `photo-${Date.now()}.jpg`, { type: "image/jpeg" })), "image/jpeg", 0.92);
    onClose();
  }
  return (
    <DialogPrimitive.Root open onOpenChange={(open) => !open && onClose()}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/50" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 flex w-[min(40rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 rounded-2xl border border-border bg-popover p-4 outline-none">
          <DialogPrimitive.Title className="font-semibold">Take a photo</DialogPrimitive.Title>
          <DialogPrimitive.Description className="sr-only">Photo from your camera</DialogPrimitive.Description>
          {problem ? (
            <p className="py-8 text-center text-sm text-muted-foreground">{problem}</p>
          ) : (
            <span className="relative flex aspect-video items-center justify-center overflow-hidden rounded-xl bg-black text-white">
              {!ready && <MatrixLoader size="lg" label="Opening the camera" className="absolute" />}
              <video ref={video} autoPlay playsInline muted onLoadedData={() => setReady(true)} className="size-full object-contain" />
            </span>
          )}
          <div className="flex justify-end gap-2">
            <Option onClick={onClose}>Close</Option>
            {!problem && <Option look="main" disabled={!ready} onClick={take}>Take photo</Option>}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

/** Speaking instead of typing: a live wave while it listens, then text. */
function Recorder({ onText, onClose, onProblem }: { onText: (text: string) => void; onClose: () => void; onProblem: (text: string) => void }) {
  const bars = React.useRef<HTMLSpanElement>(null);
  const recorder = React.useRef<MediaRecorder | null>(null);
  const keep = React.useRef(false);
  const [seconds, setSeconds] = React.useState(0);
  const [state, setState] = React.useState<"opening" | "listening" | "writing">("opening");
  const done = React.useRef({ onText, onClose, onProblem });
  done.current = { onText, onClose, onProblem };

  React.useEffect(() => {
    let gone = false;
    let stream: MediaStream | undefined;
    let sound: AudioContext | undefined;
    let frame = 0;
    let timer: ReturnType<typeof setInterval> | undefined;
    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      } catch {
        if (!gone) {
          done.current.onProblem("The microphone could not be opened. Allow it for this page in your browser.");
          done.current.onClose();
        }
        return;
      }
      if (gone) return stream.getTracks().forEach((t) => t.stop());
      const pieces: Blob[] = [];
      const made = new MediaRecorder(stream, { audioBitsPerSecond: 48_000 });
      recorder.current = made;
      made.ondataavailable = (e) => pieces.push(e.data);
      made.onstop = async () => {
        stream?.getTracks().forEach((t) => t.stop());
        clearInterval(timer);
        cancelAnimationFrame(frame);
        if (!keep.current || gone) return;
        setState("writing");
        try {
          done.current.onText(await speechToText(new Blob(pieces, { type: made.mimeType })));
        } catch (e) {
          done.current.onProblem(e instanceof Error ? e.message : "Your words could not be written down.");
        }
        done.current.onClose();
      };
      made.start(1000);
      setState("listening");
      timer = setInterval(() => setSeconds((s) => s + 1), 1000);
      sound = new AudioContext();
      const ear = sound.createAnalyser();
      ear.fftSize = 256;
      sound.createMediaStreamSource(stream).connect(ear);
      const data = new Uint8Array(ear.frequencyBinCount);
      const draw = () => {
        ear.getByteFrequencyData(data);
        const all = bars.current?.children;
        if (all)
          for (let i = 0; i < all.length; i++) {
            const level = data[2 + Math.floor((Math.abs(i - all.length / 2) / all.length) * 60)] / 255;
            (all[i] as HTMLElement).style.transform = `scaleY(${Math.max(0.12, level)})`;
          }
        frame = requestAnimationFrame(draw);
      };
      draw();
    })();
    return () => {
      gone = !keep.current;
      if (recorder.current?.state === "recording") recorder.current.stop();
      stream?.getTracks().forEach((t) => t.stop());
      clearInterval(timer);
      cancelAnimationFrame(frame);
      sound?.close().catch(() => undefined);
    };
  }, []);

  // The transcriber takes 25 MB; this is far below it.
  React.useEffect(() => {
    if (seconds >= 1800 && recorder.current?.state === "recording") {
      keep.current = true;
      recorder.current.stop();
    }
  }, [seconds]);

  return (
    <div className="flex h-9 min-w-0 flex-1 items-center gap-3">
      {state === "writing" || state === "opening" ? (
        <span className="flex min-w-0 flex-1 items-center justify-end gap-2.5 text-sm text-muted-foreground" role="status">
          <MatrixLoader variant={state === "writing" ? "twinkle" : "orbit"} />
          <span className="truncate">{state === "writing" ? "Writing down what you said" : "Opening the microphone"}</span>
        </span>
      ) : (
        <>
          <span ref={bars} aria-hidden className="flex h-7 min-w-0 flex-1 items-center justify-end gap-[3px] overflow-hidden">
            {Array.from({ length: 40 }, (_, i) => (
              <span key={i} className="h-full w-[3px] shrink-0 origin-center scale-y-[0.12] rounded-full bg-foreground/70" />
            ))}
          </span>
          <span className="shrink-0 text-sm tabular-nums text-muted-foreground">{formatTime(seconds)}</span>
          <button type="button" aria-label="Throw the recording away" onClick={onClose} className={cn(round, "bg-muted hover:bg-accent")}>
            <X className="size-[18px]" />
          </button>
          <button
            type="button"
            aria-label="Write it down"
            onClick={() => {
              keep.current = true;
              recorder.current?.stop();
            }}
            className={cn(round, "bg-primary text-primary-foreground hover:bg-primary-hover")}
          >
            <Check className="size-[18px]" />
          </button>
        </>
      )}
    </div>
  );
}

export interface ComposerHandle {
  focus: () => void;
}

export const Composer = React.forwardRef<
  ComposerHandle,
  {
    about: AgentAbout | null;
    text: string;
    onText: (text: string) => void;
    files: ReturnType<typeof useUploads>;
    working: boolean;
    sending: boolean;
    stopping: boolean;
    placeholder: string;
    /** This chat is not kept, which its dotted border says. */
    temporary: boolean;
    skill: string | null;
    /** Only before the first message. */
    onSkill: ((name: string | null) => void) | null;
    permission: Permission;
    onPermission: (value: Permission) => void;
    onSend: () => void;
    onStop: () => void;
    onProblem: (text: string) => void;
    /** Meters beside the microphone. */
    children?: React.ReactNode;
  }
>(function Composer(p, ref) {
  const area = React.useRef<HTMLTextAreaElement>(null);
  const photos = React.useRef<HTMLInputElement>(null);
  const any = React.useRef<HTMLInputElement>(null);
  const lens = React.useRef<HTMLInputElement>(null);
  const [camera, setCamera] = React.useState(false);
  const [speaking, setSpeaking] = React.useState(false);
  React.useImperativeHandle(ref, () => ({ focus: () => area.current?.focus() }));

  React.useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, window.innerHeight * 0.34)}px`;
  }, [p.text, speaking]);

  const { uploads } = p.files;
  const loading = uploads.some((u) => u.state === "sending");
  const broken = uploads.some((u) => u.state === "failed");
  const something = p.text.trim() !== "" || uploads.length > 0;
  const can = something && !loading && !broken && !p.sending;
  const picked = p.about?.skills.find((s) => s.name === p.skill);

  function take(e: React.ChangeEvent<HTMLInputElement>) {
    p.files.add(Array.from(e.target.files ?? []));
    e.target.value = "";
    area.current?.focus();
  }

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && area.current?.focus()}
      className={cn(
        "flex cursor-text flex-col rounded-[26px] bg-card transition-colors",
        p.temporary
          ? "border-2 border-dotted border-muted-foreground/60 p-[7px] focus-within:border-muted-foreground"
          : "border border-border p-2 focus-within:border-muted-foreground/45"
      )}
    >
      {uploads.length > 0 && (
        <ul className="flex max-h-[30svh] flex-wrap gap-2 overflow-y-auto p-1 pb-2">
          {uploads.map((u) => (
            <Chip key={u.key} upload={u} onRemove={() => p.files.remove(u.key)} />
          ))}
        </ul>
      )}
      {picked && (
        <span className="mx-1 mb-1 flex w-fit max-w-full items-center gap-1.5 rounded-lg bg-muted py-1 pl-2.5 pr-1 text-sm">
          <span className="truncate">{picked.title}</span>
          <button type="button" aria-label={`Without ${picked.title}`} onClick={() => p.onSkill?.(null)} className="flex size-5 cursor-pointer items-center justify-center rounded-full hover:bg-accent">
            <X className="size-3.5" />
          </button>
        </span>
      )}
      <textarea
        ref={area}
        value={p.text}
        rows={1}
        aria-label="Message"
        placeholder={p.placeholder}
        onChange={(e) => p.onText(e.target.value)}
        onPaste={(e) => {
          const pasted = Array.from(e.clipboardData.files);
          if (pasted.length) {
            e.preventDefault();
            p.files.add(pasted);
          }
        }}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
          // On a phone Enter is a new line; the button sends.
          if (window.matchMedia("(pointer: coarse)").matches) return;
          e.preventDefault();
          if (can) p.onSend();
        }}
        className={cn("w-full resize-none bg-transparent px-2.5 pb-2 pt-1.5 text-base leading-6 outline-none placeholder:text-muted-foreground", speaking && "hidden")}
      />
      <div className="flex items-center gap-1.5">
        {speaking ? (
          <Recorder
            onProblem={p.onProblem}
            onClose={() => setSpeaking(false)}
            onText={(said) => {
              if (!said.trim()) return p.onProblem("No words were heard. Try again, closer to the microphone.");
              p.onText([p.text.trimEnd(), said].filter(Boolean).join(" "));
              setTimeout(() => area.current?.focus());
            }}
          />
        ) : (
          <>
            <PlusMenu
              skills={p.about?.skills ?? []}
              permission={p.permission}
              onPermission={p.onPermission}
              onSkill={p.onSkill}
              onFiles={(kind) => (kind === "photos" ? photos : any).current?.click()}
              onCamera={() => (window.matchMedia("(pointer: coarse)").matches ? lens.current?.click() : setCamera(true))}
            />
            <span className="min-w-0 flex-1" />
            {p.children}
            <button type="button" aria-label="Speak instead of typing" onClick={() => setSpeaking(true)} className={cn(round, "text-muted-foreground hover:bg-accent hover:text-foreground")}>
              <Mic className="size-5" strokeWidth={1.75} />
            </button>
            {p.working && !something ? (
              <button type="button" aria-label="Stop" disabled={p.stopping} onClick={p.onStop} className={cn(round, "bg-muted text-foreground hover:bg-accent")}>
                {p.stopping ? <MatrixLoader variant="orbit" /> : <Square className="size-3.5" fill="currentColor" />}
              </button>
            ) : (
              <button
                type="button"
                aria-label={p.working ? "Send, it is read after the current step" : "Send"}
                disabled={!can}
                onClick={p.onSend}
                className={cn(round, can || p.sending ? "bg-primary text-primary-foreground hover:bg-primary-hover" : "bg-muted text-muted-foreground")}
              >
                {p.sending || (loading && something) ? <MatrixLoader variant="orbit" label="Sending" /> : <ArrowUp className="size-5" />}
              </button>
            )}
          </>
        )}
      </div>
      <input ref={photos} type="file" accept="image/*,video/*" multiple hidden onChange={take} />
      <input ref={any} type="file" multiple hidden onChange={take} />
      <input ref={lens} type="file" accept="image/*" capture="environment" hidden onChange={take} />
      {camera && <CameraDialog onClose={() => setCamera(false)} onPhoto={(photo) => p.files.add([photo])} />}
    </div>
  );
});
