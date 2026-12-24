import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { hasAgent } from "@/lib/agent-access";
import { auth } from "@/lib/auth";
import { Dashboard } from "./dashboard";

export const metadata = { title: "Home" };

export default async function DashboardPage() {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) redirect("/sign-in");
  return (
    <Dashboard
      userName={session.user.name}
      agent={await hasAgent(session.user as { role?: string })}
    />
  );
}
