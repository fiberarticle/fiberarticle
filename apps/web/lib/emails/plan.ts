import { FEATURES, methodLabel, rupees } from "./full-access";
import {
  appUrl,
  button,
  detailPanel,
  esc,
  eyebrow,
  footnote,
  formatWhen,
  headline,
  inlineLink,
  paragraph,
  renderShell,
  rule,
  type RenderedEmail,
} from "./shell";

export interface PlanEmailProps {
  /** First name only: the greeting reads better than a full name. */
  firstName: string;
  plan: "monthly" | "yearly";
  /** False for the first charge, true for every one after it. */
  renewal: boolean;
  /** End of the time paid for, which is also when it renews. */
  paidUntil: Date;
  /** Razorpay's payment id, pay_... */
  paymentId: string;
  paidAt: Date;
  method: string | null;
  totalInr: number;
}

/**
 * The receipt for a charge of a monthly or yearly plan, sent for the first
 * payment and for every renewal, so nobody is ever charged without a word
 * from us saying what it was for and how to stop it.
 */
export function planEmail({
  firstName,
  plan,
  renewal,
  paidUntil,
  paymentId,
  paidAt,
  method,
  totalInr,
}: PlanEmailProps): RenderedEmail {
  const url = appUrl();
  const host = url.replace(/^https?:\/\//, "");
  // The day is enough here; the hour a plan renews is Razorpay's to choose.
  const until = paidUntil.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "Asia/Kolkata",
  });

  const intro = renewal
    ? `your ${plan} plan has renewed. Every feature stays open on your account.`
    : `thank you for subscribing. Every feature is now open on your account: ${FEATURES}.`;
  const next = `Your plan renews on its own on ${until}. You can cancel anytime in Settings, under Plan: you will not be charged again, and every feature stays open until that date.`;
  const receipt: Array<[string, string]> = [
    ["Product", `Fiberarticle ${plan} plan`],
    ["Total paid", rupees(totalInr)],
    ["Paid on", formatWhen(paidAt)],
    ["Paid up to", until],
    ["Method", methodLabel(method)],
    ["Payment ID", paymentId],
  ];
  const subject = renewal
    ? "Your Fiberarticle plan has renewed"
    : "Your Fiberarticle plan is active";

  const rows = [
    eyebrow(renewal ? "Plan renewed" : "Payment received"),
    headline(renewal ? "Your plan has renewed" : "Your plan is active"),
    paragraph(`Hello ${esc(firstName)}, ${intro}`),
    detailPanel("Receipt", receipt),
    button(url, "Open Fiberarticle", "primary", 30),
    rule(30, 22),
    paragraph(next, 0),
    rule(22, 22),
    footnote(
      `Questions about this payment? Write to ${inlineLink(
        "mailto:admin@fiberarticle.com",
        "admin@fiberarticle.com"
      )} with your payment ID. This email was sent for an account at ${inlineLink(url, host)}.`
    ),
  ].join("\n");

  return {
    subject,
    html: renderShell({
      title: subject,
      preheader: `${rupees(totalInr)} received. Paid up to ${until}.`,
      headerTag: "Receipt",
      rows,
    }),
    text: [
      `Hello ${firstName}, ${intro}`,
      "",
      "Receipt",
      ...receipt.map(([label, value]) => `${label}: ${value}`),
      "",
      next,
      "",
      `Open Fiberarticle: ${url}`,
      "",
      "Questions? Write to admin@fiberarticle.com.",
    ].join("\n"),
  };
}
