import type { AppRole, AuthenticatedSession } from "@/lib/auth-session";

/** A signed-in person of the organization with the given role. */
export function testSession(role: AppRole = "admin"): AuthenticatedSession {
  return {
    userId: "u1",
    email: "dana@example.com",
    role,
    organizationId: "org-1",
    organizationName: "Example Org",
    accessToken: "token",
  };
}
