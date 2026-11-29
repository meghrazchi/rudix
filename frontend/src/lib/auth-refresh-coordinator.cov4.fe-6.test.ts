import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { refreshWithCrossTabLease } from "@/lib/auth-refresh-coordinator";
import { clearSessionStorage } from "@/lib/auth-session";

const LOCK_KEY = "rudix.auth.refresh.lock.v1";
// REFRESH_LOCK_TTL_MS + 500: the give-up timer of a waiting tab.
const GIVE_UP_MS = 15_500;

describe("cross-tab refresh lease wait", () => {
  beforeEach(() => {
    window.localStorage.clear();
    clearSessionStorage();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    clearSessionStorage();
  });

  it("ignores a give-up timer that fires after the wait already ended", async () => {
    const now = Date.now();
    window.localStorage.setItem(
      LOCK_KEY,
      JSON.stringify({
        ownerId: "other-tab",
        leaseId: "other-lease",
        acquiredAt: now,
        expiresAt: now + 60_000,
      }),
    );
    const realSetTimeout = window.setTimeout.bind(window);
    let giveUp: (() => void) | undefined;
    vi.spyOn(window, "setTimeout").mockImplementation(((
      handler: () => void,
      ms?: number,
    ) => {
      if (ms === GIVE_UP_MS) {
        giveUp = handler;
      }
      return realSetTimeout(handler, ms);
    }) as typeof window.setTimeout);
    const refresh = vi.fn(async () => "refreshed");

    const pending = refreshWithCrossTabLease(null, refresh);
    window.localStorage.removeItem(LOCK_KEY);
    window.dispatchEvent(new StorageEvent("storage", { key: LOCK_KEY }));
    await expect(pending).resolves.toBe("refreshed");

    const removeListener = vi.spyOn(window, "removeEventListener");
    expect(giveUp).toBeDefined();
    giveUp?.();

    expect(removeListener).not.toHaveBeenCalled();
    expect(refresh).toHaveBeenCalledTimes(1);
  });
});
