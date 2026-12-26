"use client";

import * as React from "react";
import {
  ArrowUp,
  Check,
  FileText,
  Paperclip,
  X,
} from "lucide-react";
import {
  PromptInput,
  PromptInputAction,
  PromptInputActions,
  PromptInputTextarea,
} from "@/components/prompt-kit/prompt-input";
import { StarBorder } from "@/components/star-border";
import { AgentIcon } from "@/components/agent/agent-icon";
import { ResearcherIcon, ReviewerIcon, WriterIcon } from "@/components/feature-icons";
import { Button } from "@/components/ui/button";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { cn } from "@/lib/utils";

const ACCEPTED_FILES = ".pdf,.doc,.docx,.txt,.md,.png,.jpg,.jpeg,.webp";

/** Small rectangle badge for one attachment: preview, name, remove cross. */
export function AttachmentBadge({
  file,
  onRemove,
}: {
  file: File;
  onRemove: () => void;
}) {
  const [preview, setPreview] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!file.type.startsWith("image/")) return;
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const sizeLabel =
    file.size > 1_048_576
      ? `${(file.size / 1_048_576).toFixed(1)} MB`
      : `${Math.max(1, Math.round(file.size / 1024))} KB`;

  return (
    <span className="flex items-center gap-2 rounded-lg border border-border bg-muted/60 py-1.5 pl-1.5 pr-1 text-xs">
      {preview ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={preview}
          alt=""
          className="size-7 shrink-0 rounded-md object-cover"
        />
      ) : (
        <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-[color-mix(in_oklab,var(--primary)_14%,transparent)] text-primary">
          <FileText className="size-4" />
        </span>
      )}
      <span className="flex min-w-0 flex-col">
        <span className="max-w-40 truncate font-medium">{file.name}</span>
        <span className="text-[10px] text-muted-foreground">{sizeLabel}</span>
      </span>
      <button
        type="button"
        aria-label={`Remove ${file.name}`}
        onClick={onRemove}
        className="ml-0.5 cursor-pointer rounded-md p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
      >
        <X className="size-3.5" />
      </button>
    </span>
  );
}

export type AgentMode = "agent" | "researcher" | "article" | "review";


interface AgentDef {
  id: AgentMode;
  label: string;
  tagline: string;
  placeholder: string;
  icon: React.ComponentType<{ className?: string }>;
  /** Brand accent from the Fiberarticle logo palette. */
  accent: string;
}

/** The Agent first, for everyone who has it. */
export const AGENT: AgentDef = {
  id: "agent",
  label: "Agent",
  tagline: "Does anything you ask, start to finish",
  placeholder: "Ask for anything...",
  icon: AgentIcon,
  accent: "#1976d2",
};

/** How the cards fan out over the input, the same on both sides. */
const FAN: Record<number, { rotate: number; drop: number }[]> = {
  3: [
    { rotate: -6, drop: 8 },
    { rotate: 0, drop: 0 },
    { rotate: 6, drop: 8 },
  ],
  4: [
    { rotate: -8, drop: 8 },
    { rotate: -2.5, drop: 0 },
    { rotate: 2.5, drop: 0 },
    { rotate: 8, drop: 8 },
  ],
};

export const AGENTS: AgentDef[] = [
  {
    id: "researcher",
    label: "Researcher",
    tagline: "Deep run across 4 scholarly indexes",
    placeholder: "Describe a research topic, question, or hypothesis...",
    icon: ResearcherIcon,
    accent: "#fca91e",
  },
  {
    id: "article",
    label: "Article Writer",
    tagline: "Researches, then writes a full article",
    placeholder: "What should your article be about?",
    icon: WriterIcon,
    accent: "#ff7db1",
  },
  {
    id: "review",
    label: "Literature Reviewer",
    tagline: "Evidence matrix, gaps, and future work",
    placeholder: "Describe the topic for a literature review...",
    icon: ReviewerIcon,
    accent: "#50c158",
  },
];

export function agentDef(mode: AgentMode): AgentDef {
  return [AGENT, ...AGENTS].find((a) => a.id === mode) ?? AGENTS[0];
}

function AgentCard({
  agent,
  selected,
  disabled,
  place,
  onSelect,
  onArrow,
}: {
  agent: AgentDef;
  place: { rotate: number; drop: number };
  selected: boolean;
  disabled?: boolean;
  onSelect: () => void;
  onArrow: (dir: -1 | 1) => void;
}) {
  const Icon = agent.icon;
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      tabIndex={selected ? 0 : -1}
      disabled={disabled}
      data-agent={agent.id}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowDown") {
          e.preventDefault();
          onArrow(1);
        } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
          e.preventDefault();
          onArrow(-1);
        }
      }}
      style={
        {
          "--tilt": `${place.rotate}deg`,
          "--ty": `${place.drop}px`,
          "--agent": agent.accent,
        } as React.CSSProperties
      }
      className={cn(
        "cursor-pointer border text-center transition-all duration-200 focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-default disabled:opacity-60",
        // Phones and tablets: the same fan, lower and tilted less, without
        // the tagline.
        "[--rot:calc(var(--tilt)*0.7)] lg:[--rot:var(--tilt)]",
        "absolute inset-x-0 bottom-0 flex h-[116px] flex-col items-center justify-start rounded-t-[20px] rounded-b-xl px-1 pt-3 lg:h-[140px] lg:rounded-t-[24px] lg:px-3 lg:pb-5 lg:pt-4",
        "[transform-origin:50%_100%] [transform:rotate(var(--rot))_translateY(var(--ty))]",
        // Chosen, a card in the middle is lifted so far that its lower end
        // would show. It grows down by as much, behind the input.
        selected && place.drop === 0 && "-bottom-4 h-[132px] lg:h-[156px]",
        selected
          ? cn(
              "z-10 border-[color-mix(in_oklab,var(--border)_60%,var(--muted-foreground))]",
              "bg-[linear-gradient(to_bottom,color-mix(in_oklab,var(--card)_88%,white),color-mix(in_oklab,var(--card)_97%,white))]",
              "dark:border-[color-mix(in_oklab,var(--agent)_35%,var(--border))]",
              "dark:bg-[linear-gradient(to_bottom,color-mix(in_oklab,var(--agent)_20%,var(--card)),color-mix(in_oklab,var(--agent)_7%,var(--card)))]",
              "shadow-[inset_0_0_26px_2px_color-mix(in_oklab,var(--agent)_30%,transparent),inset_0_1.5px_0_var(--classic-highlight),inset_0_-1px_0_var(--classic-shade),0_22px_44px_-18px_rgba(0,0,0,0.8)]",
              "[transform:rotate(var(--rot))_translateY(calc(var(--ty)-12px))]"
            )
          : cn(
              "border-[color-mix(in_oklab,var(--border)_72%,var(--muted-foreground))]",
              "bg-[linear-gradient(to_bottom,color-mix(in_oklab,var(--card)_84%,white)_0%,color-mix(in_oklab,var(--card)_95%,white)_100%)]",
              "dark:border-[color-mix(in_oklab,var(--agent)_22%,var(--border))]",
              "dark:bg-[linear-gradient(to_bottom,color-mix(in_oklab,var(--agent)_13%,var(--card)),color-mix(in_oklab,var(--agent)_4%,var(--card))_75%)]",
              "shadow-[inset_0_1.5px_0_var(--classic-highlight),inset_0_-1px_0_var(--classic-shade),0_20px_40px_-18px_rgba(0,0,0,0.75)]",
              "hover:brightness-[1.06] hover:[transform:rotate(var(--rot))_translateY(calc(var(--ty)-6px))]"
            )
      )}
    >
      {selected && (
        <span className="absolute right-1.5 top-1.5 flex size-4 items-center justify-center rounded-full bg-[var(--agent)] text-white shadow lg:right-2.5 lg:top-2.5 lg:size-5">
          <Check className="size-2.5 lg:size-3" />
        </span>
      )}
      {/* Counter-rotate the content so the text stays horizontal while the
          wedge itself fans out. */}
      <span className="flex flex-col items-center gap-1.5 [transform:rotate(calc(var(--rot)*-1))]">
        <span
          className={cn(
            "flex size-9 shrink-0 items-center justify-center rounded-full transition-colors [&_svg]:size-[18px] lg:size-10",
            selected
              ? "bg-[color-mix(in_oklab,var(--agent)_30%,transparent)] text-[var(--agent)]"
              : "bg-[color-mix(in_oklab,var(--agent)_16%,transparent)] text-[var(--agent)]"
          )}
        >
          <Icon />
        </span>
        <span
          className={cn(
            "text-[12px] font-bold leading-tight tracking-tight lg:text-sm",
            selected ? "text-foreground" : "text-foreground/85"
          )}
        >
          {agent.label}
        </span>
        <span className="hidden px-1 text-[11px] leading-snug text-muted-foreground lg:line-clamp-2">
          {agent.tagline}
        </span>
      </span>
    </button>
  );
}

/**
 * The Fiberarticle composer: a fan of agent wedges arched over a thick
 * chat input. Pick who works on the request, then describe it.
 */
export function AgentComposer({
  withAgent = false,
  mode,
  onModeChange,
  value,
  onValueChange,
  onSubmit,
  isLoading = false,
  disabled = false,
  attachments = [],
  onAttach,
  onRemoveAttachment,
  footerRight,
  className,
}: {
  withAgent?: boolean;
  mode: AgentMode;
  onModeChange: (mode: AgentMode) => void;
  value: string;
  onValueChange: (value: string) => void;
  onSubmit: () => void;
  isLoading?: boolean;
  disabled?: boolean;
  /** Files attached via the paperclip, shown as removable badges. */
  attachments?: File[];
  onAttach?: (files: File[]) => void;
  onRemoveAttachment?: (index: number) => void;
  /** Extra info rendered next to the submit button. */
  footerRight?: React.ReactNode;
  className?: string;
}) {
  const agent = agentDef(mode);
  const all = withAgent ? [AGENT, ...AGENTS] : AGENTS;
  const fileInputRef = React.useRef<HTMLInputElement>(null);

  function moveSelection(from: AgentMode, dir: -1 | 1) {
    const index = all.findIndex((a) => a.id === from);
    const next = all[(index + dir + all.length) % all.length];
    onModeChange(next.id);
    // Keep focus on the radio that is now checked (roving tabindex).
    requestAnimationFrame(() => {
      document
        .querySelector<HTMLButtonElement>(`[data-agent="${next.id}"]`)
        ?.focus();
    });
  }

  return (
    <div className={cn("flex w-full flex-col", className)}>
      {/* The arched fan, tucked behind the input's top edge. */}
      <div
        role="radiogroup"
        aria-label="Choose an agent"
        className="relative -mb-3 h-[128px] px-1 lg:h-[150px]"
      >
        {all.map((a, i) => (
          <div
            key={a.id}
            className="absolute bottom-0 h-full"
            style={{ left: `calc(${(i * 100) / all.length}% + 2px)`, width: `calc(${100 / all.length}% - 4px)` }}
          >
            <AgentCard
              agent={a}
              place={FAN[all.length][i]}
              selected={mode === a.id}
              disabled={disabled || isLoading}
              onSelect={() => onModeChange(a.id)}
              onArrow={(dir) => moveSelection(a.id, dir)}
            />
          </div>
        ))}
      </div>

      <div className="relative z-10">
        <StarBorder
          radius={26}
          className="w-full shadow-[0_24px_60px_-26px_rgba(0,0,0,0.65)]"
        >
        <PromptInput
          isLoading={isLoading}
          value={value}
          onValueChange={onValueChange}
          onSubmit={onSubmit}
          className="w-full rounded-[24px] border-0 bg-[linear-gradient(to_bottom,color-mix(in_oklab,var(--card)_88%,white),color-mix(in_oklab,var(--card)_97%,white)_50%)] shadow-[inset_0_1.5px_0_var(--classic-highlight)]"
        >
          <div className="flex flex-col">
            <PromptInputTextarea
              placeholder={agent.placeholder}
              aria-label={`Message for ${agent.label}`}
              disabled={disabled}
              className="min-h-32 px-5 pt-5"
              onPaste={(e) => {
                // Ctrl+V with files on the clipboard attaches them.
                const files = Array.from(e.clipboardData?.files ?? []);
                if (files.length > 0 && onAttach) {
                  e.preventDefault();
                  onAttach(files);
                }
              }}
            />
            {attachments.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-2 px-4">
                {attachments.map((file, index) => (
                  <AttachmentBadge
                    key={`${file.name}-${file.size}-${index}`}
                    file={file}
                    onRemove={() => onRemoveAttachment?.(index)}
                  />
                ))}
              </div>
            )}
            <PromptInputActions className="mt-3 w-full justify-between px-3 pb-3">
              <div className="flex items-center gap-2">
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept={mode === "agent" ? undefined : ACCEPTED_FILES}
                  className="hidden"
                  onChange={(e) => {
                    const files = Array.from(e.target.files ?? []);
                    if (files.length > 0) onAttach?.(files);
                    e.target.value = "";
                  }}
                />
                <PromptInputAction tooltip="Attach files (PDF, Word, text, images)">
                  <Button
                    variant="outline"
                    size="icon-sm"
                    className="rounded-full"
                    type="button"
                    aria-label="Attach files"
                    disabled={disabled || isLoading}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Paperclip />
                  </Button>
                </PromptInputAction>
              </div>
              <div className="flex items-center gap-3">
                {footerRight}
                <Button
                  size="icon"
                  className="rounded-2xl"
                  disabled={!value.trim() || isLoading || disabled}
                  onClick={onSubmit}
                  aria-label={`Send to ${agent.label}`}
                >
                  {isLoading ? (
                    <MatrixLoader variant="orbit" label="Starting" />
                  ) : (
                    <ArrowUp />
                  )}
                </Button>
              </div>
            </PromptInputActions>
          </div>
        </PromptInput>
        </StarBorder>
      </div>
    </div>
  );
}
