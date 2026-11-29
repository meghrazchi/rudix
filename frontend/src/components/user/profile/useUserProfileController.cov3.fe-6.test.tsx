import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionState } from "@/lib/auth-session";

const mocks = vi.hoisted(() => ({
  authState: { status: "authenticated", session: null } as SessionState,
  getMe: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mocks.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), refresh: vi.fn() }),
}));
vi.mock("@/lib/settings-preferences", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/settings-preferences")>();
  return {
    ...actual,
    loadSettingsPreferences: async () =>
      actual.createDefaultSettingsPreferences(),
  };
});
vi.mock("@/lib/api/profile", () => ({
  getProfileCapabilities: () => ({
    meEnabled: true,
    preferencesEnabled: true,
    signOutAllDevicesEnabled: true,
    deleteAccountEnabled: true,
    avatarEnabled: true,
    changePasswordEnabled: true,
  }),
  getMe: () => mocks.getMe(),
  updateMe: vi.fn(),
  uploadAvatar: vi.fn(),
  removeAvatar: vi.fn(),
  signOutAllDevices: vi.fn(),
  deletePersonalAccount: vi.fn(),
  changePassword: vi.fn(),
}));

import { useUserProfileController } from "@/components/user/profile/useUserProfileController";

function renderController() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return renderHook(() => useUserProfileController(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

beforeEach(() => {
  mocks.getMe.mockReset();
  mocks.getMe.mockResolvedValue({
    id: "user-1",
    email: "alex.jones@example.com",
    name: null,
    avatarUrl: null,
    createdAt: null,
  });
  mocks.authState = {
    status: "authenticated",
    session: {
      userId: "user-1",
      email: "alex.jones@example.com",
      role: "member",
      organizationId: "org-1",
      organizationName: "Acme",
    },
  };
});

describe("useUserProfileController", () => {
  it("discards an edited name back to blank when the profile has none", async () => {
    const { result } = renderController();
    await waitFor(() => {
      expect(mocks.getMe).toHaveBeenCalled();
      expect(result.current.nameValue).toBe("");
    });
    act(() => result.current.setNameValue("Typed"));
    expect(result.current.nameValue).toBe("Typed");
    act(() => result.current.handleDiscard());
    expect(result.current.nameValue).toBe("");
  });

  it("does not touch the clipboard without a session", async () => {
    mocks.authState = { status: "authenticated", session: null };
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const { result } = renderController();
    await waitFor(() => expect(mocks.getMe).toHaveBeenCalled());
    act(() => result.current.handleCopyUserId());
    expect(writeText).not.toHaveBeenCalled();
  });
});
