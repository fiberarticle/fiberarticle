import "server-only";
import { prisma } from "@/lib/db";

/** Whether this person sees the agent: everyone with a paid account (others
 * only see the unlock page), and admins alone while the owner keeps it closed
 * on the Admin page. Only for what is shown; the API decides
 * for itself (get_agent_user_id in apps/api/security.py). */
export async function hasAgent(user: { role?: string }): Promise<boolean> {
  if (user.role === "admin") return true;
  try {
    const rows = await prisma.$queryRaw<{ closed: boolean }[]>`
      SELECT coalesce((value->>'agent_closed')::boolean, false) AS closed FROM app_settings WHERE id = 1`;
    return rows[0]?.closed !== true;
  } catch {
    // The table is made by the API at its first start.
    return false;
  }
}
