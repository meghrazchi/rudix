import { getMyPreferences } from "@/lib/api/profile";
import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  landingPath,
  resolveAuthenticatedNavigationTarget,
} from "@/lib/navigation/access";

const PREFERENCE_TIMEOUT_MS = 2_000;

/** The chosen first page. Sign-in never waits long or fails because of it. */
async function preferredLandingPage(): Promise<string | null> {
  const timeout = new Promise<null>((resolve) => {
    setTimeout(() => resolve(null), PREFERENCE_TIMEOUT_MS);
  });
  const preference = getMyPreferences()
    .then((preferences) => preferences.landingPage ?? null)
    .catch(() => null);
  return Promise.race([preference, timeout]);
}

/**
 * Where to go after sign-in: the page that was asked for, else the person's
 * own first page. The backend still sends `/dashboard`, the former home, when
 * a sign-in link named no page.
 */
export async function resolveSignedInTarget(
  next: string | null | undefined,
  session: AuthenticatedSession,
): Promise<string> {
  if (next && next !== "/dashboard") {
    return resolveAuthenticatedNavigationTarget(next, session);
  }
  return landingPath(session, await preferredLandingPage());
}
