import "server-only";
import { prisma } from "@/lib/db";

/** Whether this person sees the agent: admins always, everyone once the owner
 * has opened it on the Admin page. Only for what is shown; the API decides
 * for itself (get_agent_user_id in apps/api/security.py). */
export async function hasAgent(user: { role?: string }): Promise<boolean> {
  if (user.role === "admin") return true;
  try {
    const rows = await prisma.$queryRaw<{ open: boolean }[]>`
      SELECT coalesce((value->>'agent_open')::boolean, false) AS open FROM app_settings WHERE id = 1`;
    return rows[0]?.open === true;
  } catch {
    // The table is made by the API at its first start.
    return false;
  }
}
