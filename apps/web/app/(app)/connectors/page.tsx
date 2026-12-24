import { headers } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { Connectors } from "@/components/agent/connectors";
import { hasAgent } from "@/lib/agent-access";
import { auth } from "@/lib/auth";

export const metadata = { title: "Connectors" };

export default async function ConnectorsPage() {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) redirect("/sign-in");
  if (!(await hasAgent(session.user as { role?: string }))) notFound();
  return <Connectors />;
}
