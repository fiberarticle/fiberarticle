import { redirect } from "next/navigation";

import { FINDER_URL } from "@/lib/access";

/** The way back to the journal finder on the website after signing in here:
 * sign-in only ever continues to a path of this app (see safeNext). */
export default function JournalsFinderPage() {
  redirect(FINDER_URL);
}
