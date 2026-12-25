import { waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  query: "",
  isLoading: false,
}));

vi.mock("next/navigation", () => {
  const router = { replace: mocks.replace, push: vi.fn() };
  return {
    usePathname: () => "/settings",
    useRouter: () => router,
    useSearchParams: () => new URLSearchParams(mocks.query),
  };
});
vi.mock("@/lib/use-permissions", async () => {
  const { ROLE_PERMISSIONS } = await import("@/lib/role-permissions");
  return {
    useEffectivePermissions: () => ({
      permissions: ROLE_PERMISSIONS.owner,
      isLoading: mocks.isLoading,
    }),
  };
});

import {
  SettingsRedirect,
  settingsTarget,
} from "@/components/settings/SettingsRedirect";
import type { AppRole, AuthenticatedSession } from "@/lib/auth-session";
import { ROLE_PERMISSIONS } from "@/lib/role-permissions";
import { renderWithProviders } from "@/test/render";

const session = (role: AppRole): AuthenticatedSession => ({
  userId: "u1",
  email: "u@example.com",
  role,
  organizationId: "org-1",
  organizationName: "Org",
});

beforeEach(() => {
  mocks.replace.mockReset();
  mocks.query = "";
  mocks.isLoading = false;
});

describe("settingsTarget", () => {
  it.each([
    ["", "owner", "/admin/organization"],
    ["tab=organization", "admin", "/admin/organization"],
    ["tab=security", "owner", "/admin/security/policy"],
    [
      "tab=billing&checkout=success",
      "owner",
      "/admin/organization/billing?checkout=success",
    ],
    ["tab=billing", "billing_admin", "/admin/organization/billing"],
    ["tab=security&x=1", "member", "/user/profile?x=1"],
    ["tab=profile", "owner", "/user/profile"],
    ["tab=unknown", "owner", "/user/profile"],
  ] as const)("?%s as %s goes to %s", (query, role, expected) => {
    expect(
      settingsTarget(
        new URLSearchParams(query),
        session(role),
        ROLE_PERMISSIONS[role],
      ),
    ).toBe(expected);
  });
});

describe("SettingsRedirect", () => {
  it("replaces the address once permissions are known", async () => {
    mocks.query = "tab=security";
    mocks.isLoading = true;
    const view = renderWithProviders(<SettingsRedirect />, {
      session: session("owner"),
    });
    expect(mocks.replace).not.toHaveBeenCalled();
    mocks.isLoading = false;
    view.rerender(<SettingsRedirect />);
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/admin/security/policy"),
    );
  });

  it("waits for a session", () => {
    renderWithProviders(<SettingsRedirect />);
    expect(mocks.replace).not.toHaveBeenCalled();
  });
});
