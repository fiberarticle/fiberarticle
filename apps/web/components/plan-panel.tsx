"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { BadgeCheck, Lock } from "lucide-react";

import { ledgerLabel } from "@/components/ledger";
import { REFUND_URL, TERMS_URL } from "@/components/paywall";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Skeleton } from "@/components/ui/skeleton";
import { FINDER_URL, formatRupees, yearlySaving } from "@/lib/access";
import { apiFetch, ApiError } from "@/lib/api";
import { AZURE_PORTAL_URL, marketplaceLockReason } from "@/lib/marketplace";
import type { BillingStatus, PlanSubscription } from "@/lib/types";
import { useUnlock } from "@/lib/unlock";

function when(value: string | null): string {
  if (!value) return "";
  return new Date(value).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** One sentence on a monthly or yearly plan, whatever state it is in. */
function planSentence(sub: PlanSubscription): string {
  const name =
    sub.plan === "monthly"
      ? `Monthly plan, ${formatRupees(sub.price_inr)} a month.`
      : `Yearly plan, ${formatRupees(sub.price_inr)} a year.`;
  const until = when(sub.period_end);
  switch (sub.state) {
    case "active":
      return `${name} Renews on ${until}.`;
    case "past_due":
      return `${name} The renewal due on ${until} has not gone through yet. Razorpay is trying again, and your features stay open for a few days.`;
    case "cancelled":
      return `${name} Cancelled: every feature stays open until ${until}, and you will not be charged again.`;
    case "ended":
      return `Your ${sub.plan} plan ended on ${until}. Your work is safe and opens again with any plan.`;
  }
}

/**
 * Settings, Plan tab: whether the account has full access, how it got it,
 * and every payment or change behind it. A locked account can buy from here
 * as well as from the unlock page.
 */
export function PlanPanel() {
  const router = useRouter();
  const [status, setStatus] = React.useState<BillingStatus | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    apiFetch<BillingStatus>("/v1/billing")
      .then(setStatus)
      .catch((e) =>
        setError(
          e instanceof ApiError ? e.message : "The Fiberarticle API is unreachable."
        )
      );
  }, []);

  const [confirmCancel, setConfirmCancel] = React.useState(false);
  const [cancelling, setCancelling] = React.useState(false);
  const [cancelError, setCancelError] = React.useState<string | null>(null);

  async function cancelPlan() {
    setCancelling(true);
    setCancelError(null);
    try {
      setStatus(
        await apiFetch<BillingStatus>("/v1/billing/subscription/cancel", {
          method: "POST",
        })
      );
      setConfirmCancel(false);
    } catch (e) {
      setCancelError(
        e instanceof ApiError
          ? e.message
          : "Could not cancel. Check your connection and try again."
      );
    } finally {
      setCancelling(false);
    }
  }

  const { start, phase, error: payError, busy } = useUnlock((next) => {
    setStatus(next);
    // The layout decides between the unlock page and the features on the
    // server; refreshing makes it decide again.
    router.refresh();
  });

  if (error) return <Callout tone="error">{error}</Callout>;
  if (!status) {
    return (
      <div className="flex flex-col gap-3">
        <Skeleton className="h-6 w-40" />
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-4 w-1/2" />
      </div>
    );
  }

  const full = status.access === "full";
  const paid = status.history.find(
    (r) => r.status === "paid" && r.sku === "full_access"
  );
  const plan = status.subscription;
  const subscribed = status.via === "subscription" && plan !== null;
  const monthly = status.plans.find((p) => p.id === "monthly")?.price_inr ?? 0;
  const yearly = status.plans.find((p) => p.id === "yearly")?.price_inr ?? 0;
  const granted = status.history.find((r) => r.status === "granted");
  const microsoft = status.marketplace.find((s) => s.status === "Subscribed");
  const lockReason = full ? null : marketplaceLockReason(status.marketplace);
  const price = status.price;

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col gap-2">
        <span className="text-sm font-medium">Your plan</span>
        <div className="flex items-center gap-2">
          {full ? (
            <Badge variant="success">
              <BadgeCheck /> Full access
            </Badge>
          ) : (
            <Badge variant="warning">
              <Lock /> Locked
            </Badge>
          )}
        </div>
        <span className="text-sm text-muted-foreground">
          {status.via === "admin"
            ? "Admin accounts always have full access."
            : status.via === "payment" && paid
              ? `Paid once on ${when(paid.paid_at)}. Nothing to renew: every feature stays open.`
              : subscribed
                ? planSentence(plan)
              : status.via === "microsoft" && microsoft
                ? `Through your Microsoft Marketplace subscription${
                    microsoft.term_end
                      ? `, paid up to ${when(microsoft.term_end)}${
                          microsoft.auto_renew ? " and renewing on its own" : ""
                        }`
                      : ""
                  }. Every feature is open.`
                : status.via === "grant" && granted
                  ? `Given by an admin on ${when(granted.paid_at ?? granted.created_at)}. Every feature is open.`
                  : (lockReason ??
                    (plan
                      ? planSentence(plan)
                      : "Every feature is locked until you subscribe or buy lifetime access."))}
        </span>
        {subscribed && plan.plan === "yearly" && (
          <span className="text-sm text-muted-foreground">
            Your plan includes the{" "}
            <a
              href={FINDER_URL}
              className="font-medium text-primary hover:underline"
            >
              Journal Finder
            </a>
            .
          </span>
        )}
        {status.marketplace.length > 0 && (
          <span className="text-xs text-muted-foreground">
            Microsoft bills and manages the subscription: find it in the{" "}
            <a
              href={AZURE_PORTAL_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-2"
            >
              Azure portal
            </a>{" "}
            under SaaS.
          </span>
        )}
      </div>

      {subscribed && plan.runs_limit !== null && plan.runs_used !== null && (
        <div className="flex flex-col gap-2">
          <span className="flex items-baseline justify-between gap-3 text-sm">
            <span className="font-medium">Research tasks this month</span>
            <span className="tabular-nums text-muted-foreground">
              {plan.runs_used} of {plan.runs_limit}
            </span>
          </span>
          <span
            role="progressbar"
            aria-label="Research tasks used this month"
            aria-valuenow={plan.runs_used}
            aria-valuemin={0}
            aria-valuemax={plan.runs_limit}
            className="h-2 overflow-hidden rounded-full bg-secondary"
          >
            <span
              className="block h-full rounded-full bg-primary"
              style={{
                width: `${Math.min(100, (plan.runs_used / plan.runs_limit) * 100)}%`,
              }}
            />
          </span>
          {plan.state === "active" && (
            <span className="text-xs text-muted-foreground">
              A fresh {plan.runs_limit} open on {when(plan.runs_reset_at)}.
              Resuming or retrying a failed one does not count.
            </span>
          )}
        </div>
      )}

      {subscribed && plan.state !== "cancelled" && (
        <div className="flex flex-col gap-3">
          {confirmCancel ? (
            <>
              <span className="text-sm text-muted-foreground">
                Cancel your {plan.plan} plan? You will not be charged again, and
                every feature stays open until {when(plan.period_end)}. Your work
                stays saved.
              </span>
              <span className="flex flex-wrap gap-2">
                <Button
                  variant="destructive"
                  onClick={cancelPlan}
                  disabled={cancelling}
                  loading={cancelling}
                >
                  Cancel my plan
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => setConfirmCancel(false)}
                  disabled={cancelling}
                >
                  Keep it
                </Button>
              </span>
            </>
          ) : (
            <Button
              variant="secondary"
              className="w-fit"
              onClick={() => setConfirmCancel(true)}
            >
              Cancel plan
            </Button>
          )}
          {cancelError && <Callout tone="error">{cancelError}</Callout>}
        </div>
      )}

      {!full && status.payments_open && (
        <>
          <div className="h-px bg-border" />
          <div className="flex flex-col gap-3">
            <span className="text-sm font-medium">Subscribe</span>
            <span className="text-sm text-muted-foreground">
              {status.runs_per_month} research tasks a month. A year costs{" "}
              {yearlySaving(monthly, yearly)}% less than twelve months.
            </span>
            <span className="flex flex-wrap gap-2">
              <Button onClick={() => start("monthly")} disabled={busy}>
                {formatRupees(monthly)} a month
              </Button>
              <Button onClick={() => start("yearly")} disabled={busy}>
                {formatRupees(yearly)} a year
              </Button>
            </span>
          </div>
        </>
      )}

      {subscribed && plan.plan === "monthly" && status.payments_open && (
        <>
          <div className="h-px bg-border" />
          <div className="flex flex-col gap-3">
            <span className="text-sm font-medium">Move to the yearly plan</span>
            <span className="text-sm text-muted-foreground">
              It adds the Journal Finder and costs{" "}
              {yearlySaving(monthly, yearly)}% less than twelve months. The new
              year starts the moment you pay and your monthly plan stops
              renewing. Time left on it is not refunded.
            </span>
            <Button
              className="w-fit"
              onClick={() => start("yearly")}
              disabled={busy}
            >
              {formatRupees(yearly)} a year
            </Button>
          </div>
        </>
      )}

      {(!full || subscribed) && (
        <>
          <div className="h-px bg-border" />
          <div className="flex flex-col gap-3">
            <span className="text-sm font-medium">
              {subscribed ? "Move to lifetime access" : "Lifetime access"}
            </span>
            <span className="text-sm text-muted-foreground">
              {subscribed
                ? `No monthly limit and nothing to renew. Your plan stops renewing the moment you pay. ${
                    plan.plan === "yearly"
                      ? "Lifetime access does not include the Journal Finder: yours stays open until the year you paid for ends. "
                      : ""
                  }`
                : ""}
              {formatRupees(price.plan_inr)} once, plus{" "}
              {formatRupees(price.fee_inr)} payment gateway charges:{" "}
              {formatRupees(price.total_inr)} in all.
            </span>
            {status.payments_open ? (
              <Button
                className="w-fit"
                variant={subscribed ? "secondary" : "default"}
                onClick={() => start("lifetime")}
                disabled={busy}
                loading={busy}
              >
                {phase === "confirming"
                  ? "Confirming your payment"
                  : price.total_inr
                    ? `Pay ${formatRupees(price.total_inr)}`
                    : "Continue to payment"}
              </Button>
            ) : (
              <Callout tone="info">
                Payments open soon. Write to{" "}
                <a href="mailto:admin@fiberarticle.com">admin@fiberarticle.com</a>{" "}
                and we will set up your access.
              </Callout>
            )}
            {payError && <Callout tone="error">{payError}</Callout>}
            <span className="text-xs text-muted-foreground">
              No refunds. By paying you agree to the{" "}
              <a
                href={TERMS_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-2"
              >
                Terms
              </a>{" "}
              and the{" "}
              <a
                href={REFUND_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-2"
              >
                Refund policy
              </a>
              .
            </span>
          </div>
        </>
      )}

      {status.history.length > 0 && (
        <>
          <div className="h-px bg-border" />
          <div className="flex flex-col gap-2">
            <span className="text-sm font-medium">History</span>
            <ul className="flex flex-col divide-y divide-border rounded-xl border border-border">
              {status.history.map((row) => {
                const line = ledgerLabel(row);
                return (
                  <li key={row.id} className="flex flex-col gap-1 px-3 py-2.5">
                    <span className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm">{line.title}</span>
                      <Badge variant={line.tone}>{line.status}</Badge>
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {when(row.paid_at ?? row.created_at)}
                      {line.detail ? ` · ${line.detail}` : ""}
                    </span>
                  </li>
                );
              })}
            </ul>
            {(status.via === "payment" || status.via === "subscription") && (
              <span className="text-xs text-muted-foreground">
                Questions about a payment? Write to admin@fiberarticle.com with
                the payment ID.
              </span>
            )}
          </div>
        </>
      )}
    </div>
  );
}
