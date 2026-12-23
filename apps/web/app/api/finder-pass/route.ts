import { auth } from "@/lib/auth";

/**
 * GET /api/finder-pass, called by the journal finder on the public website.
 *
 * Tells it who is signed in here, as a pass the API accepts for the finder
 * and for nothing else (FINDER_AUDIENCE in apps/api/security.py). The
 * website never gets the ordinary token, which opens the whole account. The
 * pass says nothing about the plan: the API looks that up on every search.
 *
 * { pass: null } means nobody is signed in.
 */

export const dynamic = "force-dynamic";

const FINDER_AUDIENCE = "fiberarticle-journal-finder";

const ORIGINS = (
  process.env.FINDER_ORIGINS ??
  "https://fiberarticle.com,https://www.fiberarticle.com"
)
  .split(",")
  .map((origin) => origin.trim())
  .filter(Boolean);

export async function GET(request: Request) {
  // Only the website may read the answer: without these headers the browser
  // keeps it from any other site.
  const origin = request.headers.get("origin") ?? "";
  if (!ORIGINS.includes(origin)) {
    return Response.json({ detail: "Not found" }, { status: 404 });
  }
  const headers = {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Credentials": "true",
    "Cache-Control": "no-store",
    Vary: "Origin",
  };

  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return Response.json({ pass: null }, { headers });

  const { token } = await auth.api.signJWT({
    body: {
      payload: {
        sub: session.user.id,
        role: (session.user as { role?: string }).role ?? "user",
        aud: FINDER_AUDIENCE,
        iat: Math.floor(Date.now() / 1000),
      },
    },
  });
  return Response.json({ pass: token }, { headers });
}
