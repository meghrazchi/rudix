import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearSessionStorage, writeSessionToStorage } from "@/lib/auth-session";

type Coordinator = typeof import("@/lib/auth-refresh-coordinator");

const LOCK_KEY = "rudix.auth.refresh.lock.v1";

const session = {
  userId: "user-1",
  email: "user@example.com",
  role: "member" as const,
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "token-1",
};

async function loadTab(): Promise<Coordinator> {
  vi.resetModules();
  return import("@/lib/auth-refresh-coordinator");
}

function foreignLease(expiresInMs: number): string {
  const now = Date.now();
  return JSON.stringify({
    ownerId: "other-tab",
    leaseId: "other-lease",
    acquiredAt: now,
    expiresAt: now + expiresInMs,
  });
}

describe("cross-tab refresh lease edge cases", () => {
  beforeEach(() => {
    window.localStorage.clear();
    clearSessionStorage();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.doUnmock("@/lib/auth-session");
    window.localStorage.clear();
    clearSessionStorage();
  });

  it.each([
    ["not json", "{nope"],
    ["null", "null"],
    ["an array", "[]"],
    ["wrong field types", JSON.stringify({ ownerId: 1 })],
    [
      "missing expiresAt",
      JSON.stringify({ ownerId: "a", leaseId: "b", acquiredAt: 1 }),
    ],
  ])("ignores a lock record that is %s", async (_name, raw) => {
    window.localStorage.setItem(LOCK_KEY, raw);
    const tab = await loadTab();
    const refresh = vi.fn(async () => "ok");
    await expect(tab.refreshWithCrossTabLease(null, refresh)).resolves.toBe(
      "ok",
    );
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem(LOCK_KEY)).toBeNull();
  });

  it("waits for a foreign lease and proceeds after a storage release event", async () => {
    window.localStorage.setItem(LOCK_KEY, foreignLease(60_000));
    const tab = await loadTab();
    const refresh = vi.fn(async () => "after-release");
    const pending = tab.refreshWithCrossTabLease(null, refresh);
    await new Promise((r) => setTimeout(r, 120));
    expect(refresh).not.toHaveBeenCalled();

    window.localStorage.removeItem(LOCK_KEY);
    window.dispatchEvent(new StorageEvent("storage", { key: "unrelated" }));
    window.dispatchEvent(new StorageEvent("storage", { key: LOCK_KEY }));
    await expect(pending).resolves.toBe("after-release");
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("re-checks on a storage event without a key", async () => {
    window.localStorage.setItem(LOCK_KEY, foreignLease(60_000));
    const tab = await loadTab();
    const pending = tab.refreshWithCrossTabLease(null, async () => "cleared");
    await new Promise((r) => setTimeout(r, 20));
    window.localStorage.removeItem(LOCK_KEY);
    window.dispatchEvent(new StorageEvent("storage", { key: null }));
    await expect(pending).resolves.toBe("cleared");
  });

  it("takes over once a foreign lease expires", async () => {
    window.localStorage.setItem(LOCK_KEY, foreignLease(80));
    const tab = await loadTab();
    const refresh = vi.fn(async () => "took-over");
    await expect(tab.refreshWithCrossTabLease(null, refresh)).resolves.toBe(
      "took-over",
    );
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("returns the in-tab session instead of refreshing when it changed while waiting", async () => {
    window.localStorage.setItem(LOCK_KEY, foreignLease(60_000));
    const tab = await loadTab();
    const refresh = vi.fn(async () => "never");
    const pending = tab.refreshWithCrossTabLease(null, refresh);
    await new Promise((r) => setTimeout(r, 60));
    writeSessionToStorage(session);
    await expect(pending).resolves.toEqual(session);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("stops waiting after the lease TTL even if the holder never releases", async () => {
    vi.useFakeTimers();
    window.localStorage.setItem(LOCK_KEY, foreignLease(20_000));
    const tab = await loadTab();
    const refresh = vi.fn(async () => "late");
    const pending = tab.refreshWithCrossTabLease(null, refresh);
    await vi.advanceTimersByTimeAsync(15_600);
    expect(refresh).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(5_000);
    await expect(pending).resolves.toBe("late");
  });

  it("retries when another tab overwrites the lease during the settle delay", async () => {
    const tab = await loadTab();
    const refresh = vi.fn(async () => "second-try");
    const pending = tab.refreshWithCrossTabLease(null, refresh);
    await new Promise((r) => setTimeout(r, 5));
    window.localStorage.setItem(LOCK_KEY, foreignLease(60_000));
    await new Promise((r) => setTimeout(r, 60));
    expect(refresh).not.toHaveBeenCalled();
    // The foreign holder is not evicted by our cleanup.
    expect(window.localStorage.getItem(LOCK_KEY)).toContain("other-tab");
    window.localStorage.removeItem(LOCK_KEY);
    window.dispatchEvent(new StorageEvent("storage", { key: LOCK_KEY }));
    await expect(pending).resolves.toBe("second-try");
  });

  it("releases the lease even when the refresh rejects", async () => {
    const tab = await loadTab();
    await expect(
      tab.refreshWithCrossTabLease(null, async () => {
        throw new Error("refresh failed");
      }),
    ).rejects.toThrow("refresh failed");
    expect(window.localStorage.getItem(LOCK_KEY)).toBeNull();
  });

  it("falls back to a time-based actor id without crypto.randomUUID", async () => {
    vi.stubGlobal("crypto", {});
    const tab = await loadTab();
    let seenOwner = "";
    await tab.refreshWithCrossTabLease(null, async () => {
      seenOwner = JSON.parse(
        window.localStorage.getItem(LOCK_KEY) ?? "{}",
      ).ownerId;
      return "ok";
    });
    expect(seenOwner).toMatch(/^\d+-[0-9a-f]+$/);
  });

  it("clears the lease on demand and is inert without a window", async () => {
    const tab = await loadTab();
    window.localStorage.setItem(LOCK_KEY, foreignLease(1000));
    tab.clearCrossTabRefreshLease();
    expect(window.localStorage.getItem(LOCK_KEY)).toBeNull();

    vi.stubGlobal("window", undefined);
    expect(() => tab.clearCrossTabRefreshLease()).not.toThrow();
  });

  it("does not wait or lock during SSR and returns the changed session", async () => {
    const reads = vi.fn().mockReturnValueOnce(null).mockReturnValue(session);
    vi.doMock("@/lib/auth-session", () => ({
      readSessionFromStorage: reads,
      SESSION_STORAGE_EVENT_NAME: "rudix:session",
    }));
    const tab = await loadTab();
    vi.stubGlobal("window", undefined);
    const refresh = vi.fn();
    await expect(tab.refreshWithCrossTabLease(null, refresh)).resolves.toEqual(
      session,
    );
    expect(refresh).not.toHaveBeenCalled();
  });

  it("treats blank and missing tokens as the same session fingerprint", async () => {
    const tab = await loadTab();
    const blank = { ...session, accessToken: "   " };
    writeSessionToStorage({ ...session, accessToken: null });
    await expect(
      tab.refreshWithCrossTabLease(blank, async () => "refreshed"),
    ).resolves.toBe("refreshed");
    await expect(
      tab.refreshWithCrossTabLease(
        { ...session, accessToken: "old" },
        async () => "refreshed",
      ),
    ).resolves.toEqual({ ...session, accessToken: null });
  });

  it("backs off when another tab wins the write race for the lease", async () => {
    const tab = await loadTab();
    const original = Storage.prototype.setItem;
    let raced = false;
    const spy = vi
      .spyOn(Storage.prototype, "setItem")
      .mockImplementation(function (this: Storage, key: string, value: string) {
        original.call(this, key, value);
        if (key === LOCK_KEY && !raced) {
          raced = true;
          original.call(this, LOCK_KEY, foreignLease(60_000));
        }
      });
    const refresh = vi.fn(async () => "after-race");
    const pending = tab.refreshWithCrossTabLease(null, refresh);
    await new Promise((r) => setTimeout(r, 80));
    expect(refresh).not.toHaveBeenCalled();
    spy.mockRestore();
    window.localStorage.removeItem(LOCK_KEY);
    window.dispatchEvent(new StorageEvent("storage", { key: LOCK_KEY }));
    await expect(pending).resolves.toBe("after-race");
  });
});
