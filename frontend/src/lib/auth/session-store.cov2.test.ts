// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

import {
  clearSession,
  getSession,
  setSession,
  subscribe,
} from "@/lib/auth/session-store";

describe("session store without a window (server render)", () => {
  it("notifies listeners and skips the legacy window event", () => {
    expect(typeof window).toBe("undefined");
    const listener = vi.fn();
    const unsubscribe = subscribe(listener);

    setSession({
      userId: "user-1",
      email: "user@example.com",
      role: "member",
      organizationId: "org-1",
      organizationName: "Org One",
      accessToken: "access-token-1",
    });
    expect(listener).toHaveBeenCalledTimes(1);
    expect(getSession()?.accessToken).toBe("access-token-1");

    clearSession();
    expect(listener).toHaveBeenCalledTimes(2);
    expect(getSession()).toBeNull();
    unsubscribe();
  });
});
