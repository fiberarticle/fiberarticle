import { headers } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { AgentChat } from "@/components/agent/chat";
import { hasAgent } from "@/lib/agent-access";
import { auth } from "@/lib/auth";

export const metadata = { title: "Agent" };

/** One page for a new chat (/agent) and every kept one (/agent/<id>), so that
 * the first message does not load the page again. Who may see it is
 * decided on the Admin page; the API checks it as well. */
export default async function AgentPage() {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) redirect("/sign-in");
  if (!(await hasAgent(session.user as { role?: string }))) notFound();
  return <AgentChat firstName={session.user.name.trim().split(/\s+/)[0]} />;
}
