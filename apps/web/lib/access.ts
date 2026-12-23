/**
 * Who may use the features.
 *
 * Everything in Fiberarticle is locked until the account has lifetime access,
 * a running monthly or yearly plan, or access an admin gave by hand. Admins always pass. The value comes from
 * "user".access, which only the API writes (apps/api/billing.py), and the
 * API checks it again on every feature request, so this is the display side
 * of a rule enforced there.
 */
export function hasFullAccess(user: {
  role?: string | null;
  access?: string | null;
}): boolean {
  return user.role === "admin" || user.access === "full";
}

/** The journal finder on the website. It comes with the yearly plan only, so
 * hasFullAccess says nothing about it; the API decides (billing.finder_standing). */
export const FINDER_URL = "https://fiberarticle.com/journals-finder/";

/** How much less a year costs than twelve months, in whole percent. */
export function yearlySaving(monthly: number, yearly: number): number {
  return Math.round((1 - yearly / (monthly * 12)) * 100);
}

/** "₹19,999": Indian digit grouping, no decimals. */
export function formatRupees(rupees: number): string {
  return `₹${Math.round(rupees).toLocaleString("en-IN")}`;
}
