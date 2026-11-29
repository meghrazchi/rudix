import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const request = vi.hoisted(() => ({
  refreshAccessToken: vi.fn(),
  performLogout: vi.fn(async () => undefined),
  syncSessionRefreshState: vi.fn(),
}));
vi.mock("@/lib/api/request", () => request);

import { clearSessionStorage, writeSessionToStorage } from "@/lib/auth-session";
import { useAuthSession } from "@/lib/use-auth-session";

const session = {
  userId: "user-1",
  email: "user@example.com",
  role: "member" as const,
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "token-1",
};

describe("useAuthSession startup refresh outcomes", () => {
  beforeEach(() => {
    request.refreshAccessToken.mockReset();
    request.syncSessionRefreshState.mockReset();
    clearSessionStorage();
  });
  afterEach(() => clearSessionStorage());

  it("keeps a cached session when the startup refresh rejects", async () => {
    writeSessionToStorage(session);
    request.refreshAccessToken.mockRejectedValue(new Error("network"));
    const { result } = renderHook(() => useAuthSession());
    await waitFor(() =>
      expect(request.refreshAccessToken).toHaveBeenCalledWith({
        trigger: "startup",
      }),
    );
    await new Promise((r) => setTimeout(r, 20));
    expect(result.current.state).toEqual({ status: "authenticated", session });
  });

  it("falls to unauthenticated when the refresh rejects without a session", async () => {
    request.refreshAccessToken.mockRejectedValue(new Error("network"));
    const { result } = renderHook(() => useAuthSession());
    expect(result.current.state.status).toBe("loading");
    await waitFor(() =>
      expect(result.current.state.status).toBe("unauthenticated"),
    );
  });

  it("syncs the refreshed session into the refresh state", async () => {
    request.refreshAccessToken.mockResolvedValue(session);
    renderHook(() => useAuthSession());
    await waitFor(() =>
      expect(request.syncSessionRefreshState).toHaveBeenCalledWith(session),
    );
  });

  it("ignores a refresh that settles after unmount", async () => {
    let resolveRefresh: (s: typeof session | null) => void = () => {};
    request.refreshAccessToken.mockImplementation(
      () => new Promise((resolve) => (resolveRefresh = resolve)),
    );
    const { unmount } = renderHook(() => useAuthSession());
    await waitFor(() => expect(request.refreshAccessToken).toHaveBeenCalled());
    request.syncSessionRefreshState.mockClear();
    unmount();
    await act(async () => {
      resolveRefresh(session);
      await Promise.resolve();
    });
    expect(request.syncSessionRefreshState).not.toHaveBeenCalledWith(session);
  });
});
