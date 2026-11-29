import { describe, expect, it } from "vitest";

import { resolveAuthenticatedNavigationTarget } from "@/lib/app-routes";
import type { AuthenticatedSession } from "@/lib/auth-session";

describe("resolveAuthenticatedNavigationTarget without a session", () => {
  it("sends the user to login with the normalized path as next", () => {
    expect(
      resolveAuthenticatedNavigationTarget(
        "/documents/?tab=all",
        null as unknown as AuthenticatedSession,
      ),
    ).toBe("/login?next=%2Fdocuments");
  });
});
