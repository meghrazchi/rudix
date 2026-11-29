import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { refreshWithCrossTabLease } from "@/lib/auth-refresh-coordinator";

const reads = vi.hoisted(() => vi.fn());

vi.mock("@/lib/auth-session", () => ({
  readSessionFromStorage: () => reads(),
  SESSION_STORAGE_EVENT_NAME: "rudix:session",
}));

const LOCK_KEY = "rudix.auth.refresh.lock.v1";

const session = {
  userId: "user-1",
  email: "user@example.com",
  role: "member" as const,
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "token-1",
};

describe("cross-tab refresh lease without a window", () => {
  beforeEach(() => {
    window.localStorage.clear();
    reads.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("neither locks nor waits, and returns the session that changed", async () => {
    reads.mockReturnValueOnce(null).mockReturnValue(session);
    vi.stubGlobal("window", undefined);
    const refresh = vi.fn();

    await expect(refreshWithCrossTabLease(null, refresh)).resolves.toEqual(
      session,
    );
    expect(refresh).not.toHaveBeenCalled();
    expect(reads).toHaveBeenCalledTimes(3);
  });

  it("leaves the lease alone when the window is gone at cleanup", async () => {
    reads.mockReturnValue(null);

    await expect(
      refreshWithCrossTabLease(null, async () => {
        vi.stubGlobal("window", undefined);
        return "done";
      }),
    ).resolves.toBe("done");

    vi.unstubAllGlobals();
    expect(window.localStorage.getItem(LOCK_KEY)).not.toBeNull();
  });
});
