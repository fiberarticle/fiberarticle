"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  Check,
  CircleCheck,
  Infinity as InfinityIcon,
  Info,
  RefreshCw,
  X,
  type LucideIcon,
} from "lucide-react";

import "@/components/plan-cards.css";
import { FiberMark } from "@/components/wordmark";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { FINDER_URL, formatRupees, yearlySaving } from "@/lib/access";
import { apiFetch, ApiError } from "@/lib/api";
import { marketplaceLockReason } from "@/lib/marketplace";
import type { BillingStatus, PlanId } from "@/lib/types";
import { useUnlock, type Product } from "@/lib/unlock";
import { cn } from "@/lib/utils";

/** Where the policies the buyer agrees to live. */
export const TERMS_URL = "https://fiberarticle.com/terms/";
export const REFUND_URL = "https://fiberarticle.com/refund-policy/";

// What every plan opens, in the words of the website's pricing page. The
// accents are the sidebar's, so each feature reads as the one inside.
const FEATURES = [
  {
    accent: "#fca91e",
    title: "AI Researcher",
    body: "finds the right papers from 200 million+ across scholarly indexes.",
  },
  {
    accent: "#50c158",
    title: "AI Literature Reviewer",
    body: "builds your evidence matrix and shows the gaps to work on.",
  },
  {
    accent: "#ff7db1",
    title: "AI Article Writer",
    body: "researches your topic, then writes a full manuscript.",
  },
  {
    accent: "#4f90e4",
    title: "AI Assistant",
    body: "answers your research questions with citations from real papers.",
  },
  {
    accent: "#d49a63",
    title: "Extract",
    body: "fills your own columns from papers, with a quote for every cell.",
  },
  {
    accent: "#ffd98a",
    title: "Every export",
    body: "Word, PDF, LaTeX and HTML, in your journal\u2019s template.",
  },
];

/** The tongues of the flame above a card: place, height and flicker timing.
 * Negative delays start them mid-cycle, so it never pulses as one block. */
const TONGUES = [
  ["10%", "66%", "3.7s", "-1.2s"],
  ["28%", "75%", "3.2s", "-2.3s"],
  ["42%", "72%", "4.1s", "-0.4s"],
  ["56%", "70%", "3.4s", "-1.8s"],
  ["70%", "64%", "3.9s", "-2.9s"],
];

/** One plan, drawn like the website's pricing page: a lit head with the price
 * and the button, over a dark panel with what it covers. The colours and the
 * light come from plan-cards.css, picked by tone. */
function PlanCard({
  tone,
  icon: Icon,
  label,
  accent,
  title,
  periods,
  rupees,
  caption,
  note,
  lead,
  finder,
  action,
}: {
  tone: "blue" | "brown";
  icon: LucideIcon;
  label: string;
  accent: string;
  title: string;
  periods?: React.ReactNode;
  rupees?: number;
  caption: string;
  note: string;
  /** The one line in which the plans differ: bold part, then the rest. */
  lead: [string, string];
  /** Whether the plan opens the journal finder. Only the yearly one does. */
  finder: boolean;
  action: React.ReactNode;
}) {
  return (
    <div className="fa-plan-slot">
      <article className="fa-plan" data-tone={tone}>
        <div className="fa-plan-flame">
          <div className="fa-plan-fire" aria-hidden="true">
            <div className="fa-plan-fire-sway">
              <div className="fa-plan-fire-body" />
            </div>
            {TONGUES.map(([left, height, duration, delay]) => (
              <span
                key={left}
                className="fa-plan-fire-tongue"
                style={
                  {
                    left,
                    height,
                    "--fa-tongue-duration": duration,
                    "--fa-tongue-delay": delay,
                  } as React.CSSProperties
                }
              />
            ))}
          </div>
          <p className="fa-plan-flame-label">
            <Icon className="fa-plan-flame-icon" aria-hidden="true" />
            {label}
            <span className="fa-plan-accent">{accent}</span>
          </p>
        </div>

        <div className="fa-plan-head">
          <div className="fa-plan-art" aria-hidden="true">
            <div className="fa-plan-art-crisp" />
          </div>
          <h2 className={cn("fa-plan-title", periods && "fa-plan-title-short")}>
            {title}
          </h2>
          {periods}
          <div className="fa-plan-price">
            {rupees ? (
              <span className="fa-plan-amount">{formatRupees(rupees)}</span>
            ) : (
              <span className="flex h-10 w-28 items-center">
                <MatrixLoader size="lg" label="Loading the price" />
              </span>
            )}
            <span className="fa-plan-caption">{caption}</span>
          </div>
          <div className="fa-plan-action">
            {action}
            <p className="fa-plan-note">
              <Info className="fa-plan-note-icon" aria-hidden="true" />
              {note}
            </p>
          </div>
        </div>

        <section className="fa-plan-panel">
          <div className="fa-plan-panel-glow" aria-hidden="true">
            <div className="fa-plan-panel-burn" />
            <div className="fa-plan-panel-lit">
              <div className="fa-plan-panel-fill" />
              <div className="fa-plan-panel-rim" />
            </div>
          </div>
          <p className="fa-plan-panel-head">
            <Icon className="fa-plan-panel-icon" aria-hidden="true" />
            <span className="fa-plan-accent">What you get</span>
          </p>
          <div className="fa-plan-panel-body">
            <div className="fa-plan-panel-inner">
              <ul className="fa-plan-list">
                <li className="fa-plan-row">
                  <Check className="fa-plan-tick" aria-hidden="true" />
                  <span>
                    <strong className="fa-plan-feature">{lead[0]}</strong>{" "}
                    {lead[1]}
                  </span>
                </li>
                {FEATURES.map((f) => (
                  <li key={f.title} className="fa-plan-row">
                    <Check className="fa-plan-tick" aria-hidden="true" />
                    <span>
                      <strong
                        className="fa-plan-feature"
                        style={{ color: f.accent }}
                      >
                        {f.title}:
                      </strong>{" "}
                      {f.body}
                    </span>
                  </li>
                ))}
                <li className={cn("fa-plan-row", !finder && "fa-plan-row-out")}>
                  {finder ? (
                    <Check className="fa-plan-tick" aria-hidden="true" />
                  ) : (
                    <X className="fa-plan-tick" aria-hidden="true" />
                  )}
                  <span>
                    <strong
                      className="fa-plan-feature"
                      style={finder ? { color: "#50c158" } : undefined}
                    >
                      Journal Finder:
                    </strong>{" "}
                    {finder
                      ? "matches your paper with real journals and conferences."
                      : "not included, it comes with the yearly plan only."}
                  </span>
                </li>
              </ul>
            </div>
          </div>
        </section>
      </article>
    </div>
  );
}

/**
 * The page a locked account sees in place of every feature.
 *
 * Shown by the app layout for any route while the account is locked, so
 * there is no way around it in the browser; the API refuses feature calls
 * from locked accounts as well (402), which is the part that actually
 * protects anything.
 */
export function Paywall({
  userName,
  buyNow = null,
  fromFinder = false,
  onBack,
}: {
  userName: string;
  /** Chosen on the pricing page: its checkout opens without another click. */
  buyNow?: Product | null;
  /** They came from the journal finder on the website, and go back to it once
   * the yearly plan is paid. */
  fromFinder?: boolean;
  /** Set when the page was opened over the dashboard preview: shows a way
   * back to it. */
  onBack?: () => void;
}) {
  const router = useRouter();
  const [status, setStatus] = React.useState<BillingStatus | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    try {
      setStatus(await apiFetch<BillingStatus>("/v1/billing"));
      setLoadError(null);
    } catch (e) {
      setLoadError(
        e instanceof ApiError
          ? e.message
          : "The Fiberarticle API is unreachable. This page will recover once it is back."
      );
    }
  }, []);

  // Until the first answer arrives, keep asking, so a page opened while the
  // API was restarting recovers by itself.
  const loaded = status !== null;
  React.useEffect(() => {
    if (loaded) return;
    load();
    const interval = setInterval(load, 10_000);
    return () => clearInterval(interval);
  }, [loaded, load]);

  const { start, phase, error, busy } = useUnlock((paid) => {
    // The layout decides what to show from the session on the server, so a
    // refresh is what swaps this page for the one they came to.
    const toFinder = fromFinder && paid.subscription?.plan === "yearly";
    setTimeout(
      () => (toFinder ? window.location.assign(FINDER_URL) : router.refresh()),
      1400
    );
  });

  // Someone who paid in another tab, or was given access by an admin, lands
  // here with a stale page: the status says full, so just refresh.
  React.useEffect(() => {
    if (status?.access === "full") router.refresh();
  }, [status, router]);

  const [period, setPeriod] = React.useState<PlanId>(
    buyNow === "yearly" ? "yearly" : "monthly"
  );
  // Which of the two buttons was pressed, so only that one shows progress.
  const [buying, setBuying] = React.useState<Product | null>(null);
  const buy = React.useCallback(
    (product: Product) => {
      setBuying(product);
      start(product);
    },
    [start]
  );

  // Once only: closing the checkout leaves them here with both plans in view,
  // and the address is tidied so a refresh does not open it again.
  const opened = React.useRef(false);
  React.useEffect(() => {
    if (!buyNow || opened.current) return;
    if (!status?.payments_open || status.access === "full") return;
    opened.current = true;
    window.history.replaceState(null, "", window.location.pathname);
    buy(buyNow);
  }, [buyNow, status, buy]);

  const price = status?.price;
  const monthly = status?.plans.find((p) => p.id === "monthly")?.price_inr;
  const yearly = status?.plans.find((p) => p.id === "yearly")?.price_inr;
  const planPrice = period === "monthly" ? monthly : yearly;
  const firstName = userName.trim().split(/\s+/)[0];
  const ended = status?.subscription?.state === "ended" ? status.subscription : null;
  const lockReason =
    marketplaceLockReason(status?.marketplace) ??
    (ended
      ? `Your ${ended.plan} plan ended on ${new Date(ended.period_end).toLocaleDateString(
          undefined,
          { day: "numeric", month: "long" }
        )}. Your work is safe and opens again with any plan.`
      : null);

  if (phase === "done") {
    return (
      <div className="flex min-h-[calc(100svh-9.5rem)] items-center justify-center md:min-h-[calc(100vh-8rem)]">
        <div className="flex max-w-md flex-col items-center gap-3 text-center">
          <CircleCheck className="size-10 text-success" />
          <h1 className="text-2xl font-semibold tracking-tight">
            You are in{firstName ? `, ${firstName}` : ""}.
          </h1>
          <p className="text-sm text-muted-foreground">
            Payment received. Every feature is now open on your account, and a
            receipt is on its way to your inbox.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-[calc(100svh-9.5rem)] items-center justify-center md:min-h-[calc(100vh-8rem)]">
      <section className="flex w-full max-w-4xl flex-col gap-6 md:-mt-6">
        {onBack && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onBack}
            className="-mb-2 w-fit self-start text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft />
            Back to the dashboard
          </Button>
        )}
        <div className="flex flex-col items-center gap-2 text-center">
          <FiberMark size={64} />
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
            Unlock Fiberarticle
          </h1>
          <p className="max-w-lg text-sm text-muted-foreground sm:text-base">
            Subscribe by the month or the year, or pay once and use it
            forever. Every plan opens every feature of the app. The Journal
            Finder on our website comes with the yearly plan only.
          </p>
        </div>

        {loadError && <Callout tone="error">{loadError}</Callout>}
        {lockReason && <Callout tone="warning">{lockReason}</Callout>}

        {status && !status.payments_open && (
          <Callout tone="info">
            Payments open soon. Write to{" "}
            <a href="mailto:admin@fiberarticle.com">admin@fiberarticle.com</a>{" "}
            and we will set up your access.
          </Callout>
        )}
        {error && <Callout tone="error">{error}</Callout>}

        <div className="fa-pricing">
          <div className="fa-plans">
            <PlanCard
              tone="blue"
              icon={RefreshCw}
              label="Full access"
              accent="every agent included"
              title="Subscribe"
              periods={
                <div className="fa-plan-periods" role="group" aria-label="Billing period">
                  {(["monthly", "yearly"] as const).map((id) => (
                    <button
                      key={id}
                      type="button"
                      className="fa-plan-period"
                      aria-pressed={period === id}
                      disabled={busy}
                      onClick={() => setPeriod(id)}
                    >
                      {id === "monthly" ? "Monthly" : "Yearly"}
                      {id === "yearly" && monthly && yearly ? (
                        <span className="fa-plan-save">
                          Save {yearlySaving(monthly, yearly)}%
                        </span>
                      ) : null}
                    </button>
                  ))}
                </div>
              }
              rupees={planPrice}
              caption={period === "monthly" ? "a month" : "a year"}
              note={
                period === "yearly" && yearly
                  ? `About ${formatRupees(yearly / 12)} a month, paid once a year`
                  : "Renews every month. Pay by UPI or card"
              }
              lead={[`${status?.runs_per_month ?? 30} research tasks`, "a month."]}
              finder={period === "yearly"}
              action={
                <Button
                  variant="secondary"
                  size="lg"
                  className="fa-plan-cta"
                  disabled={!status?.payments_open || busy}
                  loading={busy && buying === period}
                  onClick={() => buy(period)}
                >
                  Subscribe
                </Button>
              }
            />
            <PlanCard
              tone="brown"
              icon={InfinityIcon}
              label="Pay once"
              accent="yours forever"
              title="Pay once, use it forever"
              rupees={price?.plan_inr}
              caption="one-time"
              note={
                price
                  ? `Plus ${formatRupees(price.fee_inr)} gateway charges: ${formatRupees(price.total_inr)} in all`
                  : "Gateway charges are added at checkout"
              }
              lead={["Unlimited research tasks.", "Pay once, nothing renews."]}
              finder={false}
              action={
                <Button
                  variant="secondary"
                  size="lg"
                  className="fa-plan-cta"
                  disabled={!status?.payments_open || busy}
                  loading={busy && buying === "lifetime"}
                  onClick={() => buy("lifetime")}
                >
                  Buy lifetime access
                </Button>
              }
            />
          </div>
        </div>

        {phase === "confirming" && (
          <p role="status" className="flex items-center justify-center gap-2 text-sm font-medium">
            <MatrixLoader variant="pulse" /> Confirming your payment
          </p>
        )}

        <p className="text-center text-xs leading-relaxed text-muted-foreground">
          Paid through Razorpay. Plans renew by UPI Autopay or card; lifetime
          access also takes netbanking and wallets. By paying you agree to the{" "}
          <a
            href={TERMS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-primary hover:underline"
          >
            Terms
          </a>{" "}
          and the{" "}
          <a
            href={REFUND_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-primary hover:underline"
          >
            Refund policy
          </a>
          .
        </p>

        <p className="text-center text-xs text-muted-foreground">
          Want us to do the research and manuscript preparation for you
          instead? Write to{" "}
          <a
            href="mailto:admin@fiberarticle.com"
            className="font-medium text-primary hover:underline"
          >
            admin@fiberarticle.com
          </a>
          .
        </p>
      </section>
    </div>
  );
}
