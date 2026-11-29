import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import SSOCallbackPage from "./page";

const nav = vi.hoisted(() => ({
  replace: vi.fn(),
  params: new Map<string, string>([
    ["access_token", "header.legacy.signature"],
    ["user_id", "user-2"],
    ["email", "legacy@example.com"],
  ]),
}));
const auth = vi.hoisted(() => ({
  setAuthenticatedSession: vi.fn(() => {
    throw new Error("storage blocked: internal detail");
  }),
}));
const refresh = vi.hoisted(() => ({ refreshAccessToken: vi.fn() }));

vi.mock("next/navigation", () => {
  const searchParams = {
    get: (key: string) => nav.params.get(key) ?? null,
  };
  const router = { replace: nav.replace, push: vi.fn() };
  return {
    useRouter: () => router,
    useSearchParams: () => searchParams,
    usePathname: () => "/sso/callback",
  };
});

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    setAuthenticatedSession: auth.setAuthenticatedSession,
  }),
}));

vi.mock("@/lib/api/request", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/request")>();
  return { ...actual, refreshAccessToken: refresh.refreshAccessToken };
});

describe("SSO callback page legacy failure", () => {
  it("shows a safe error when the legacy session cannot be stored", async () => {
    render(<SSOCallbackPage />);

    expect(
      await screen.findByText(/could not complete your SSO sign-in/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/internal detail/)).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to sign-in" }),
    ).toHaveAttribute("href", "/login");
    expect(nav.replace).not.toHaveBeenCalled();
    expect(refresh.refreshAccessToken).not.toHaveBeenCalled();
  });
});
