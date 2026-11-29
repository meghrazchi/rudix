import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  clearSessionStorage,
  readSessionFromStorage,
} from "@/lib/auth-session";

// 0.9.0 (R09-10): the callback URL carries no token; the page restores the
// session through the refresh cookie and accepts only a relative `next`.

const nav = vi.hoisted(() => ({
  params: new Map<string, string>(),
  replace: vi.fn(),
}));
const refresh = vi.hoisted(() => ({ refreshAccessToken: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => ({
    get: (key: string) => nav.params.get(key) ?? null,
    has: (key: string) => nav.params.has(key),
    toString: () => "",
  }),
  usePathname: () => "/sso/callback",
}));

vi.mock("@/lib/api/request", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/request")>();
  return { ...actual, refreshAccessToken: refresh.refreshAccessToken };
});

const session = {
  userId: "user-1",
  email: "user@example.com",
  role: "member" as const,
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "header.cookie-restored.signature",
};

async function renderPage() {
  const { default: SSOCallbackPage } = await import("./page");
  render(<SSOCallbackPage />);
}

describe("SSO callback page", () => {
  beforeEach(() => {
    nav.params.clear();
    nav.replace.mockReset();
    refresh.refreshAccessToken.mockReset();
    refresh.refreshAccessToken.mockResolvedValue(null);
    clearSessionStorage();
  });

  afterEach(() => {
    clearSessionStorage();
  });

  it("restores the session from the refresh cookie and follows a relative next", async () => {
    nav.params.set("status", "ok");
    nav.params.set("next", "/chat");
    refresh.refreshAccessToken.mockResolvedValue(session);

    await renderPage();

    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/chat"));
    expect(refresh.refreshAccessToken).toHaveBeenCalledWith({
      trigger: "startup",
    });
    expect(readSessionFromStorage()?.userId).toBe("user-1");
  });

  it("ignores an absolute next", async () => {
    nav.params.set("status", "ok");
    nav.params.set("next", "https://evil.example/");
    refresh.refreshAccessToken.mockResolvedValue(session);

    await renderPage();

    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
  });

  it("shows an error when the cookie gives no session", async () => {
    nav.params.set("status", "ok");
    refresh.refreshAccessToken.mockResolvedValueOnce(null);

    await renderPage();

    expect(await screen.findByText("SSO sign-in failed")).toBeTruthy();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("shows an error when the refresh fails", async () => {
    refresh.refreshAccessToken.mockRejectedValue(new Error("network"));

    await renderPage();

    expect(
      await screen.findByText(/could not complete your SSO sign-in/),
    ).toBeTruthy();
  });

  it("keeps parsing the legacy query", async () => {
    nav.params.set("access_token", "header.legacy.signature");
    nav.params.set("user_id", "user-2");
    nav.params.set("email", "legacy@example.com");
    nav.params.set("role", "admin");
    nav.params.set("organization_id", "org-2");
    nav.params.set("next", "//evil.example");

    await renderPage();

    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
    expect(readSessionFromStorage()?.accessToken).toBe(
      "header.legacy.signature",
    );
    expect(readSessionFromStorage()?.role).toBe("admin");
  });
});
