import { headers } from "next/headers";
import { redirect } from "next/navigation";

import { hasFullAccess } from "@/lib/access";
import { auth } from "@/lib/auth";

/**
 * Where the buttons on the pricing page lead: /checkout?plan=monthly, yearly
 * or lifetime. It shows nothing itself. A visitor without an account signs up
 * first and comes back here; a locked account goes on to the unlock page,
 * which opens Razorpay with that plan (see LockGate); an account that already
 * has access sees its plan in Settings, where a monthly one can move to
 * yearly.
 *
 * from=finder: they come from the journal finder on the website, and go back
 * to it once the yearly plan is paid (see Paywall).
 *
 * Outside the (app) group, whose layout would send a signed-out visitor to
 * sign in and forget which plan they had chosen.
 */
export const dynamic = "force-dynamic";

const PLANS = ["monthly", "yearly", "lifetime"];

export default async function CheckoutPage({
  searchParams,
}: {
  searchParams: Promise<{ plan?: string | string[]; from?: string | string[] }>;
}) {
  const { plan, from } = await searchParams;
  const chosen = typeof plan === "string" && PLANS.includes(plan) ? plan : null;
  const origin = from === "finder" ? "&from=finder" : "";

  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) {
    const back = chosen ? `/checkout?plan=${chosen}${origin}` : "/checkout";
    redirect(`/sign-up?next=${encodeURIComponent(back)}`);
  }
  const user = session.user as { role?: string; access?: string };
  if (hasFullAccess(user)) redirect("/dashboard?settings=plan");
  redirect(`/dashboard?buy=${chosen ?? "plan"}${origin}`);
}
