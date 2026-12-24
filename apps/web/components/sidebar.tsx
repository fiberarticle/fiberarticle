"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import posthog from "posthog-js";
import {
  ClipboardCheck,
  ChevronRight,
  CreditCard,
  HatGlasses,
  MessagesSquare,
  Lock,
  LogOut,
  Mail,
  Menu,
  MoreHorizontal,
  PanelLeft,
  Pencil,
  Pin,
  PinOff,
  Settings,
  ShieldCheck,
  SquarePen,
  Table2,
  Trash2,
  UserRound,
  X,
} from "lucide-react";
import * as CollapsiblePrimitive from "@radix-ui/react-collapsible";
import { ThemeToggle } from "@/components/theme-toggle";
import { Wordmark, FiberMark } from "@/components/wordmark";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { AgentSession } from "@/lib/agent";
import { apiFetch } from "@/lib/api";
import { authClient } from "@/lib/auth-client";
import type {
  Conversation,
  DocumentListItem,
  Extraction,
  Run,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const OPEN_SECTIONS_KEY = "fa-sidebar-open";
// The sidebar shows only the newest few per feature; the full history
// lives on the feature's own page, reached through the More link.
const MAX_VISIBLE_ITEMS = 3;

type SectionKey = "agent" | "researcher" | "review" | "writer" | "assistant" | "extract";

interface HistoryItem {
  id: string;
  title: string;
  pinned: boolean;
  href: string;
}

interface SectionDef {
  key: SectionKey;
  label: string;
  icon: React.ComponentType<{
    className?: string;
    style?: React.CSSProperties;
  }>;
  /** Brand accent from the Fiberarticle agent palette. */
  accent: string;
  /** The feature's dedicated page: the label navigates here. */
  landing: string;
  load: () => Promise<HistoryItem[]>;
  rename: (id: string, title: string) => Promise<unknown>;
  pin: (id: string, pinned: boolean) => Promise<unknown>;
  remove: (id: string) => Promise<unknown>;
}

const patch = (path: string, body: Record<string, unknown>) =>
  apiFetch(path, { method: "PATCH", body: JSON.stringify(body) });

const runsSection = (
  key: SectionKey,
  label: string,
  icon: SectionDef["icon"],
  accent: string,
  landing: string,
  mode: "research" | "literature_review"
): SectionDef => ({
  key,
  label,
  icon,
  accent,
  landing,
  load: async () =>
    (await apiFetch<Run[]>(`/v1/runs?mode=${mode}`)).map((r) => ({
      id: r.id,
      title: r.title || r.topic,
      pinned: r.pinned,
      // URLs speak the feature's name: /researcher/<id>, /literature-reviewer/<id>.
      href: `${landing}/${r.id}`,
    })),
  rename: (id, title) => patch(`/v1/runs/${id}`, { title }),
  pin: (id, pinned) => patch(`/v1/runs/${id}`, { pinned }),
  remove: (id) => apiFetch(`/v1/runs/${id}`, { method: "DELETE" }),
});

/** One chat that does everything (lib/agent-access.ts says for whom). */
const AGENT: SectionDef = {
  key: "agent",
  label: "Agent",
  icon: MessagesSquare,
  accent: "#1f9e8f",
  landing: "/agent",
  load: async () =>
    (await apiFetch<AgentSession[]>("/v1/agent/sessions")).map((s) => ({
      id: s.id,
      title: s.title,
      pinned: s.pinned,
      href: `/agent/${s.id}`,
    })),
  rename: (id, title) => patch(`/v1/agent/sessions/${id}`, { title }),
  pin: (id, pinned) => patch(`/v1/agent/sessions/${id}`, { pinned }),
  remove: (id) => apiFetch(`/v1/agent/sessions/${id}`, { method: "DELETE" }),
};

// Accents match the dashboard agent fan (components/agent-composer.tsx).
const SECTIONS: SectionDef[] = [
  runsSection(
    "researcher",
    "Researcher",
    UserRound,
    "#fca91e",
    "/researcher",
    "research"
  ),
  runsSection(
    "review",
    "Literature Reviewer",
    ClipboardCheck,
    "#50c158",
    "/literature-reviewer",
    "literature_review"
  ),
  {
    key: "writer",
    label: "Article Writer",
    icon: SquarePen,
    accent: "#ff7db1",
    landing: "/article-writer",
    load: async () =>
      (await apiFetch<DocumentListItem[]>("/v1/documents")).map((d) => ({
        id: d.id,
        title: d.title,
        pinned: d.pinned,
        href: `/article-writer/${d.id}`,
      })),
    rename: (id, title) =>
      apiFetch(`/v1/documents/${id}`, {
        method: "PUT",
        body: JSON.stringify({ title }),
      }),
    pin: (id, pinned) =>
      apiFetch(`/v1/documents/${id}`, {
        method: "PUT",
        body: JSON.stringify({ pinned }),
      }),
    remove: (id) => apiFetch(`/v1/documents/${id}`, { method: "DELETE" }),
  },
  {
    key: "assistant",
    label: "Assistant",
    // Same hat-and-glasses icon as the dashboard AI Assistant card, so the
    // two read as one feature.
    icon: HatGlasses,
    accent: "#4f90e4",
    landing: "/assistant",
    load: async () =>
      (await apiFetch<Conversation[]>("/v1/chats")).map((c) => ({
        id: c.id,
        title: c.title,
        pinned: c.pinned,
        href: `/assistant/${c.id}`,
      })),
    rename: (id, title) => patch(`/v1/chats/${id}`, { title }),
    pin: (id, pinned) => patch(`/v1/chats/${id}`, { pinned }),
    remove: (id) => apiFetch(`/v1/chats/${id}`, { method: "DELETE" }),
  },
  {
    key: "extract",
    label: "Extract",
    icon: Table2,
    accent: "#9a6b45",
    landing: "/extract",
    load: async () =>
      (await apiFetch<Extraction[]>("/v1/extractions")).map((e) => ({
        id: e.id,
        title: e.name,
        pinned: e.pinned,
        href: `/extract/${e.id}`,
      })),
    rename: (id, name) => patch(`/v1/extractions/${id}`, { name }),
    pin: (id, pinned) => patch(`/v1/extractions/${id}`, { pinned }),
    remove: (id) => apiFetch(`/v1/extractions/${id}`, { method: "DELETE" }),
  },
];

/** One history row: open on click, hover "..." menu for rename/pin/delete. */
function HistoryRow({
  item,
  active,
  onRename,
  onPin,
  onDelete,
}: {
  item: HistoryItem;
  active: boolean;
  onRename: (title: string) => void;
  onPin: () => void;
  onDelete: () => void;
}) {
  const [editing, setEditing] = React.useState(false);
  const [draft, setDraft] = React.useState(item.title);
  const [menuOpen, setMenuOpen] = React.useState(false);

  function commitRename() {
    setEditing(false);
    const next = draft.trim();
    if (next && next !== item.title) onRename(next);
    else setDraft(item.title);
  }

  if (editing) {
    return (
      <input
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commitRename}
        onKeyDown={(e) => {
          if (e.key === "Enter") commitRename();
          if (e.key === "Escape") {
            setDraft(item.title);
            setEditing(false);
          }
        }}
        className="w-full rounded-lg border border-ring bg-transparent px-2 py-1 text-[13px] outline-none"
      />
    );
  }

  return (
    <div
      className={cn(
        "group/row relative flex items-center rounded-lg transition-colors",
        active
          ? "bg-[color-mix(in_oklab,var(--primary)_12%,transparent)]"
          : "hover:bg-accent"
      )}
    >
      <Link
        href={item.href}
        title={item.title}
        className={cn(
          "min-w-0 flex-1 truncate px-2 py-1.5 text-[13px]",
          active ? "font-medium text-primary" : "text-muted-foreground"
        )}
      >
        {item.title}
      </Link>
      <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
        <DropdownMenuTrigger asChild>
          <button
            aria-label={`Options for ${item.title}`}
            className={cn(
              // Touch screens have no hover: the menu button stays visible
              // below md and appears on hover from md up.
              "mr-1 shrink-0 cursor-pointer rounded-md p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-[color-mix(in_oklab,var(--foreground)_8%,transparent)] hover:text-foreground focus-visible:opacity-100 group-hover/row:opacity-100 max-md:opacity-100",
              menuOpen && "opacity-100"
            )}
          >
            <MoreHorizontal className="size-4" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent side="right" align="start" className="w-40">
          <DropdownMenuItem
            onSelect={() => {
              setDraft(item.title);
              setEditing(true);
            }}
          >
            <Pencil /> Rename
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={onPin}>
            {item.pinned ? (
              <>
                <PinOff /> Unpin
              </>
            ) : (
              <>
                <Pin /> Pin
              </>
            )}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            className="text-destructive [&_svg]:text-destructive"
            onSelect={onDelete}
          >
            <Trash2 /> Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

function Section({
  def,
  items,
  loaded,
  open,
  onOpenChange,
  activeHref,
  onMutate,
  locked,
}: {
  def: SectionDef;
  items: HistoryItem[];
  loaded: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeHref: string;
  onMutate: (
    key: SectionKey,
    update: (items: HistoryItem[]) => HistoryItem[],
    action: () => Promise<unknown>
  ) => void;
  /** No history, a lock instead of the chevron: the account is not paid. */
  locked: boolean;
}) {
  const Icon = def.icon;

  if (locked) {
    const sectionActive =
      activeHref === def.landing || activeHref.startsWith(def.landing + "/");
    return (
      <Link
        href={def.landing}
        className={cn(
          "flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-sm transition-colors",
          sectionActive
            ? "bg-[color-mix(in_oklab,var(--primary)_12%,transparent)] font-medium text-primary"
            : "text-muted-foreground hover:bg-accent hover:text-foreground"
        )}
      >
        <Icon className="size-4 shrink-0" style={{ color: def.accent }} />
        <span className="min-w-0 flex-1 truncate text-left">{def.label}</span>
        <Lock
          className="mr-1 size-3.5 shrink-0 text-muted-foreground/70"
          aria-label="Locked"
        />
      </Link>
    );
  }
  // Pinned rows take the visible spots first; the newest unpinned rows
  // fill whatever remains of the cap. Everything else sits behind More.
  const pinned = items.filter((i) => i.pinned).slice(0, MAX_VISIBLE_ITEMS);
  const recent = items
    .filter((i) => !i.pinned)
    .slice(0, Math.max(0, MAX_VISIBLE_ITEMS - pinned.length));
  const hasMore = items.length > pinned.length + recent.length;

  const row = (item: HistoryItem) => (
    <HistoryRow
      key={item.id}
      item={item}
      active={activeHref === item.href}
      onRename={(title) =>
        onMutate(
          def.key,
          (list) =>
            list.map((i) => (i.id === item.id ? { ...i, title } : i)),
          () => def.rename(item.id, title)
        )
      }
      onPin={() =>
        onMutate(
          def.key,
          (list) =>
            list.map((i) =>
              i.id === item.id ? { ...i, pinned: !item.pinned } : i
            ),
          () => def.pin(item.id, !item.pinned)
        )
      }
      onDelete={() =>
        onMutate(
          def.key,
          (list) => list.filter((i) => i.id !== item.id),
          () => def.remove(item.id)
        )
      }
    />
  );

  const sectionActive =
    activeHref === def.landing || activeHref.startsWith(def.landing + "/");

  return (
    <CollapsiblePrimitive.Root open={open} onOpenChange={onOpenChange}>
      {/* Label opens the feature's dedicated page; the chevron toggles the
          history list. */}
      <div
        className={cn(
          "group/section flex w-full items-center rounded-xl transition-colors",
          sectionActive
            ? "bg-[color-mix(in_oklab,var(--primary)_12%,transparent)]"
            : "hover:bg-accent"
        )}
      >
        <Link
          href={def.landing}
          className={cn(
            "flex min-w-0 flex-1 items-center gap-2.5 px-2.5 py-2 text-sm [&_svg]:size-4",
            sectionActive
              ? "font-medium text-primary"
              : "text-muted-foreground group-hover/section:text-foreground"
          )}
        >
          <Icon className="shrink-0" style={{ color: def.accent }} />
          <span className="min-w-0 flex-1 truncate text-left">{def.label}</span>
        </Link>
        <CollapsiblePrimitive.Trigger asChild>
          <button
            aria-label={`Toggle ${def.label} history`}
            className="mr-1.5 shrink-0 cursor-pointer rounded-md p-1 text-muted-foreground opacity-0 transition-all hover:bg-[color-mix(in_oklab,var(--foreground)_8%,transparent)] hover:text-foreground focus-visible:opacity-100 group-hover/section:opacity-100 data-[state=open]:opacity-100 max-md:opacity-100"
          >
            <ChevronRight
              className={cn("size-3.5 transition-transform", open && "rotate-90")}
            />
          </button>
        </CollapsiblePrimitive.Trigger>
      </div>
      <CollapsiblePrimitive.Content className="overflow-hidden">
        <div className="ml-4 flex flex-col gap-0.5 border-l border-border py-1 pl-2">
          {!loaded ? (
            <div className="flex flex-col gap-1 px-2 py-1">
              <MatrixLoader label="Loading" className="my-1 text-muted-foreground" />
            </div>
          ) : items.length === 0 ? (
            <p className="px-2 py-1.5 text-xs text-muted-foreground/70">
              No history yet
            </p>
          ) : (
            <>
              {pinned.length > 0 && (
                <>
                  <p className="flex items-center gap-1 px-2 pb-0.5 pt-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground/70">
                    <Pin className="size-2.5" /> Pinned
                  </p>
                  {pinned.map(row)}
                  {recent.length > 0 && <div className="my-1 h-px bg-border" />}
                </>
              )}
              {recent.map(row)}
              {hasMore && (
                <Link
                  href={def.landing}
                  className="rounded-lg px-2 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                >
                  More
                </Link>
              )}
            </>
          )}
        </div>
      </CollapsiblePrimitive.Content>
    </CollapsiblePrimitive.Root>
  );
}

export function Sidebar({
  userName,
  userEmail,
  isAdmin = false,
  agent = false,
  locked = false,
}: {
  userName: string;
  userEmail: string;
  /** Shows the Admin entry in the account menu. Cosmetic only: the page and
      the API both check the role again on the server. */
  isAdmin?: boolean;
  /** Shows the agent, and makes it what New Task opens. */
  agent?: boolean;
  /** The account has not paid: the features show a lock and no history is
      fetched (the API would refuse it). The layout shows the unlock page. */
  locked?: boolean;
}) {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [collapsed, setCollapsed] = React.useState(false);
  // Phone layout: the sidebar lives in a slide-in drawer behind a top bar.
  const [mobileOpen, setMobileOpen] = React.useState(false);

  // Navigating (tapping a row or the New Task button) closes the drawer.
  React.useEffect(() => {
    setMobileOpen(false);
  }, [pathname, searchParams]);

  React.useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  // The active row is matched on the path; legacy query-param deep links
  // (?chat=, ?id=) map onto the same path-shaped hrefs the rows use now.
  const chatParam = searchParams.get("chat");
  const idParam = searchParams.get("id");
  const activeHref =
    pathname === "/assistant" && chatParam
      ? `/assistant/${chatParam}`
      : pathname === "/extract" && idParam
        ? `/extract/${idParam}`
        : pathname;

  const [openSections, setOpenSections] = React.useState<
    Record<string, boolean>
  >({});
  const [history, setHistory] = React.useState<
    Partial<Record<SectionKey, HistoryItem[]>>
  >({});

  // Restore remembered open/closed state after mount (avoids hydration
  // mismatch with server-rendered markup).
  React.useEffect(() => {
    try {
      const stored = localStorage.getItem(OPEN_SECTIONS_KEY);
      if (stored) setOpenSections(JSON.parse(stored));
    } catch {
      // corrupted state: default to all collapsed
    }
  }, []);

  function toggleSection(key: SectionKey, open: boolean) {
    setOpenSections((prev) => {
      const next = { ...prev, [key]: open };
      localStorage.setItem(OPEN_SECTIONS_KEY, JSON.stringify(next));
      return next;
    });
  }

  const home = agent && !locked ? "/agent" : "/dashboard";
  const sections = React.useMemo(
    () => (agent ? [AGENT, ...SECTIONS] : SECTIONS),
    [agent]
  );

  const loadAll = React.useCallback(async () => {
    const results = await Promise.allSettled(sections.map((s) => s.load()));
    setHistory((prev) => {
      const next = { ...prev };
      results.forEach((result, i) => {
        if (result.status === "fulfilled") {
          next[sections[i].key] = result.value;
        }
      });
      return next;
    });
  }, [sections]);

  // Refresh on navigation (new items appear right after they are created)
  // and on a slow poll (background AI titles land without a reload).
  React.useEffect(() => {
    if (locked) return;
    loadAll();
  }, [loadAll, pathname, locked]);
  React.useEffect(() => {
    if (locked) return;
    const interval = setInterval(loadAll, 20_000);
    return () => clearInterval(interval);
  }, [loadAll, locked]);

  function onMutate(
    key: SectionKey,
    update: (items: HistoryItem[]) => HistoryItem[],
    action: () => Promise<unknown>
  ) {
    // Optimistic: update the list immediately, reconcile with the server after.
    setHistory((prev) => ({ ...prev, [key]: update(prev[key] ?? []) }));
    action()
      .catch(() => undefined)
      .finally(loadAll);
  }

  async function onSignOut() {
    await authClient.signOut();
    // The next person on this browser must not inherit this user's identity.
    posthog.reset();
    router.push("/sign-in");
    router.refresh();
  }

  // Shared between the desktop rail and the phone drawer.
  const sectionsNav = (
    <nav className="-mx-1 flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-1">
      {sections.map((section) => (
        <Section
          key={section.key}
          def={section}
          items={history[section.key] ?? []}
          loaded={history[section.key] !== undefined}
          open={!!openSections[section.key]}
          onOpenChange={(open) => toggleSection(section.key, open)}
          activeHref={activeHref}
          onMutate={onMutate}
          locked={locked}
        />
      ))}
    </nav>
  );

  const accountFooter = (
    <div className="flex flex-col gap-1 px-3 py-4">
      <div className="mb-1 h-px bg-border" />
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            className={cn(
              "flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2 py-2 text-left transition-colors hover:bg-accent",
              collapsed && "md:justify-center md:px-0"
            )}
          >
            <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-[color-mix(in_oklab,var(--primary)_20%,transparent)] text-sm font-semibold text-primary">
              {userName.slice(0, 1).toUpperCase()}
            </span>
            {!collapsed && (
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium">
                  {userName}
                </span>
                <span className="block truncate text-xs text-muted-foreground">
                  {userEmail}
                </span>
              </span>
            )}
          </button>
        </DropdownMenuTrigger>
        {/* Centered over the account card, lifted above the divider. */}
        <DropdownMenuContent
          side="top"
          align="center"
          sideOffset={14}
          className="w-[var(--radix-dropdown-menu-trigger-width)] min-w-52"
        >
          <DropdownMenuLabel className="truncate">
            {userEmail}
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          {isAdmin ? (
            <>
              <DropdownMenuItem onSelect={() => router.push("/admin")}>
                <ShieldCheck /> Admin
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => router.push("/admin/emails")}>
                <Mail /> Send emails
              </DropdownMenuItem>
            </>
          ) : null}
          {/* Opens the centered settings modal (settings-dialog.tsx). */}
          <DropdownMenuItem
            onSelect={() => router.push(`${pathname}?settings=preferences`)}
          >
            <Settings /> Settings
          </DropdownMenuItem>
          <DropdownMenuItem
            onSelect={() => router.push(`${pathname}?settings=plan`)}
          >
            <CreditCard /> {locked ? "Unlock full access" : "Plan and payments"}
          </DropdownMenuItem>
          {/* Plain row, not a menu item: only the pill is interactive,
              so the row itself never shows a hover highlight. */}
          <div className="flex items-center justify-between px-2.5 py-1.5">
            <span className="text-sm">Theme</span>
            <ThemeToggle />
          </div>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            className="text-destructive [&_svg]:text-destructive"
            onSelect={onSignOut}
          >
            <LogOut /> Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );

  return (
    <TooltipProvider delayDuration={200}>
      {/* Phone top bar: hamburger opens the drawer, quick New Task on the
          right. Sits on the window background above the raised panel. */}
      <header className="fixed inset-x-0 top-0 z-40 flex h-14 items-center justify-between bg-sidebar px-2.5 md:hidden">
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label="Open menu"
          onClick={() => setMobileOpen(true)}
          className="text-muted-foreground hover:text-foreground [&_svg]:size-5"
        >
          <Menu />
        </Button>
        <Wordmark href="/dashboard" />
        <Link href={home} aria-label="New Task">
          <Button size="icon-sm">
            <SquarePen />
          </Button>
        </Link>
      </header>

      {/* Phone drawer: backdrop plus the full expanded sidebar sliding in
          from the left edge. */}
      <div
        className={cn(
          "fixed inset-0 z-50 md:hidden",
          !mobileOpen && "pointer-events-none"
        )}
        aria-hidden={!mobileOpen}
      >
        <div
          onClick={() => setMobileOpen(false)}
          className={cn(
            "absolute inset-0 bg-black/40 backdrop-blur-[2px] transition-opacity duration-200",
            mobileOpen ? "opacity-100" : "opacity-0"
          )}
        />
        <aside
          className={cn(
            "absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col justify-between bg-sidebar transition-transform duration-200 ease-out",
            mobileOpen
              ? "translate-x-0 shadow-[8px_0_40px_rgba(0,0,0,0.25)]"
              : "-translate-x-full"
          )}
        >
          <div className="flex min-h-0 flex-1 flex-col gap-4 px-3 py-4">
            <div className="flex items-center justify-between pl-1">
              <Wordmark href="/dashboard" />
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Close menu"
                onClick={() => setMobileOpen(false)}
                className="text-muted-foreground hover:text-foreground"
              >
                <X />
              </Button>
            </div>
            <Link href={home}>
              <Button className="w-full justify-start">
                <SquarePen />
                New Task
              </Button>
            </Link>
            {sectionsNav}
          </div>
          {accountFooter}
        </aside>
      </div>

      {/* Desktop rail. No border or own background: the inset shell's
          window background shows through, and the content panel provides
          the separation. */}
      <aside
        className={cn(
          "hidden h-svh shrink-0 flex-col justify-between transition-[width] duration-200 md:flex",
          collapsed ? "w-14" : "w-64"
        )}
      >
        <div className="flex min-h-0 flex-1 flex-col gap-4 px-3 py-4">
          <div
            className={cn(
              "flex items-center",
              collapsed ? "justify-center" : "justify-between pl-1"
            )}
          >
            {collapsed ? (
              // Collapsed: the logo itself is the expand control; hovering
              // swaps it for the expand icon.
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-label="Expand sidebar"
                    onClick={() => setCollapsed(false)}
                    className="group/logo mx-auto flex size-9 cursor-pointer items-center justify-center rounded-xl transition-colors hover:bg-accent"
                  >
                    <span className="group-hover/logo:hidden">
                      <FiberMark />
                    </span>
                    <PanelLeft className="hidden size-4 rotate-180 text-muted-foreground group-hover/logo:block" />
                  </button>
                </TooltipTrigger>
                <TooltipContent side="right">Expand sidebar</TooltipContent>
              </Tooltip>
            ) : (
              <>
                <Wordmark href="/dashboard" />
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Collapse sidebar"
                  onClick={() => setCollapsed(true)}
                >
                  <PanelLeft />
                </Button>
              </>
            )}
          </div>

          <Link href={home} className={cn(collapsed && "mx-auto")}>
            {collapsed ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button size="icon-sm" aria-label="New Task">
                    <SquarePen />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="right">New Task</TooltipContent>
              </Tooltip>
            ) : (
              <Button className="w-full justify-start">
                <SquarePen />
                New Task
              </Button>
            )}
          </Link>

          {collapsed ? (
            <nav className="flex flex-col items-center gap-0.5">
              {sections.map((section) => {
                const Icon = section.icon;
                const active =
                  pathname === section.landing ||
                  pathname.startsWith(section.landing + "/");
                return (
                  <Tooltip key={section.key}>
                    <TooltipTrigger asChild>
                      <Link
                        href={section.landing}
                        aria-label={section.label}
                        className={cn(
                          "flex size-9 items-center justify-center rounded-xl transition-colors [&_svg]:size-4",
                          active
                            ? "bg-[color-mix(in_oklab,var(--primary)_12%,transparent)]"
                            : "hover:bg-accent"
                        )}
                      >
                        <Icon style={{ color: section.accent }} />
                      </Link>
                    </TooltipTrigger>
                    <TooltipContent side="right">{section.label}</TooltipContent>
                  </Tooltip>
                );
              })}
            </nav>
          ) : (
            sectionsNav
          )}
        </div>

        {accountFooter}
      </aside>
    </TooltipProvider>
  );
}
