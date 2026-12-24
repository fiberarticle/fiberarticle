import { Suspense } from "react";
import { FinishConnecting } from "@/components/agent/connectors";

export const metadata = { title: "Connecting" };

/** Where a service sends the user back to after its own sign-in page. */
export default function CallbackPage() {
  return (
    <Suspense>
      <FinishConnecting />
    </Suspense>
  );
}
