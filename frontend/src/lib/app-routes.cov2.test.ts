import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  APP_ROUTES,
  buildNavigationItems,
  evaluateRouteAccess,
  findRouteMeta,
  resolveAuthenticatedNavigationTarget,
  resolveProtectedRouteRedirect,
} from "@/lib/app-routes";
import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  buildSwitchWorkspaceUrl,
  orgAvatarColor,
  orgInitials,
  orgPlanLabel,
  roleDisplayLabel,
} from "@/lib/workspace";

const originalEnv = { ...process.env };

function session(
  overrides: Partial<AuthenticatedSession> = {},
): AuthenticatedSession {
  return {
    userId: "u1",
    email: "u@x.test",
    role: "member",
    organizationId: "org-1",
    organizationName: "Org",
    accessToken: "tok",
    ...overrides,
  };
}

beforeEach(() => {
  process.env = { ...originalEnv };
});
afterEach(() => {
  process.env = { ...originalEnv };
});

describe("route lookup and access", () => {
  it("normalizes empty paths, queries and trailing slashes", () => {
    expect(findRouteMeta("")).toBeNull();
    expect(findRouteMeta("/")).toBeNull();
    expect(findRouteMeta("/documents/?tab=1")?.key).toBe("documents");
    expect(findRouteMeta("/documents///")?.key).toBe("documents");
    expect(findRouteMeta("/documentsX")).toBeNull();
    expect(findRouteMeta("/nope/documents")).toBeNull();
  });

  it("requires an organization unless an app-auth token can resolve one", () => {
    const route = findRouteMeta("/dashboard")!;
    const noOrg = session({ organizationId: "  ", accessToken: "tok" });

    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "app";
    expect(evaluateRouteAccess(route, noOrg).allowed).toBe(true);
    expect(
      evaluateRouteAccess(
        route,
        session({ organizationId: null, accessToken: " " }),
      ),
    ).toEqual({ allowed: false, reason: "organization_required" });

    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "dev";
    expect(evaluateRouteAccess(route, noOrg)).toEqual({
      allowed: false,
      reason: "organization_required",
    });
  });

  it("denies unauthenticated and under-privileged roles", () => {
    const admin = findRouteMeta("/admin")!;
    expect(evaluateRouteAccess(admin, null)).toEqual({
      allowed: false,
      reason: "unauthenticated",
    });
    expect(evaluateRouteAccess(admin, session({ role: "viewer" }))).toEqual({
      allowed: false,
      reason: "insufficient_role",
    });
    expect(evaluateRouteAccess(admin, session({ role: "owner" })).allowed).toBe(
      true,
    );
  });

  it("applies required permissions only when a permission set is supplied", () => {
    const route = APP_ROUTES.find((r) => r.requiredPermission)!;
    const role = route.allowedRoles[0];
    const s = session({ role });
    expect(evaluateRouteAccess(route, s).allowed).toBe(true);
    expect(evaluateRouteAccess(route, s, undefined).allowed).toBe(true);
    expect(evaluateRouteAccess(route, s, null)).toEqual({
      allowed: false,
      reason: "insufficient_permission",
    });
    expect(evaluateRouteAccess(route, s, new Set())).toEqual({
      allowed: false,
      reason: "insufficient_permission",
    });
    expect(
      evaluateRouteAccess(route, s, new Set([route.requiredPermission!]))
        .allowed,
    ).toBe(true);
  });
});

describe("navigation and redirects", () => {
  it("hides routes lacking an org and disables routes lacking role or permission", () => {
    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "dev";
    const noOrg = buildNavigationItems(
      "/dashboard",
      session({ organizationId: null }),
    );
    const dashboard = noOrg.find((i) => i.key === "dashboard")!;
    expect(dashboard.hidden).toBe(true);
    expect(dashboard.disabled).toBe(false);
    expect(dashboard.disabledReason).toBeNull();

    const viewer = buildNavigationItems(
      "/admin/users/",
      session({ role: "viewer" }),
    );
    const admin = viewer.find((i) => i.key === "admin")!;
    expect(admin.isActive).toBe(true);
    expect(admin.disabled).toBe(true);
    expect(admin.disabledReason).toBe("insufficient_role");

    const noPerm = buildNavigationItems(
      "/dashboard",
      session({ role: "owner" }),
      new Set(),
    );
    expect(
      noPerm.some((i) => i.disabledReason === "insufficient_permission"),
    ).toBe(true);
    expect(
      buildNavigationItems("/dashboard", null).every((i) => i.disabled),
    ).toBe(true);
  });

  it("resolves protected-route redirects for every state", () => {
    expect(
      resolveProtectedRouteRedirect("/unknown", {
        status: "unauthenticated",
        session: null,
      }),
    ).toBeNull();
    expect(
      resolveProtectedRouteRedirect("/dashboard", {
        status: "loading",
        session: null,
      }),
    ).toBeNull();
    expect(
      resolveProtectedRouteRedirect("/dashboard", {
        status: "authenticated",
        session: session(),
      }),
    ).toBeNull();
    expect(
      resolveProtectedRouteRedirect("/admin", {
        status: "authenticated",
        session: session({ role: "viewer" }),
      }),
    ).toBe("/forbidden");
    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "dev";
    expect(
      resolveProtectedRouteRedirect("/dashboard", {
        status: "authenticated",
        session: session({ organizationId: null }),
      }),
    ).toBe("/organization-onboarding");
  });

  it("resolves the navigation target for a signed-in user", () => {
    expect(resolveAuthenticatedNavigationTarget("/somewhere/", session())).toBe(
      "/somewhere",
    );
    expect(
      resolveAuthenticatedNavigationTarget("/documents?x=1", session()),
    ).toBe("/documents");
    expect(
      resolveAuthenticatedNavigationTarget(
        "/admin",
        session({ role: "viewer" }),
      ),
    ).toBe("/forbidden");
    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "dev";
    expect(
      resolveAuthenticatedNavigationTarget(
        "/dashboard",
        session({ organizationId: null }),
      ),
    ).toBe("/organization-onboarding");
  });
});

describe("workspace helpers", () => {
  it("derives initials from one, two or no words", () => {
    expect(orgInitials("   ")).toBe("W");
    expect(orgInitials("acme")).toBe("AC");
    expect(orgInitials("Acme Corp Ltd")).toBe("AC");
  });

  it("picks a stable avatar colour and a default for blank names", () => {
    expect(orgAvatarColor("  ")).toEqual({ bg: "#ece9ff", text: "#3525cd" });
    expect(orgAvatarColor("Acme")).toEqual(orgAvatarColor("Acme"));
    expect(orgAvatarColor("Acme").bg).toMatch(/^#[0-9a-f]{6}$/);
  });

  it("labels plans and falls back to the trimmed raw value", () => {
    expect(orgPlanLabel(null)).toBeNull();
    expect(orgPlanLabel(undefined)).toBeNull();
    expect(orgPlanLabel("")).toBeNull();
    expect(orgPlanLabel(" PROFESSIONAL ")).toBe("Pro");
    expect(orgPlanLabel("  custom-plan ")).toBe("custom-plan");
  });

  it("labels roles", () => {
    expect(roleDisplayLabel("security_admin")).toBe("Security Admin");
    expect(roleDisplayLabel("owner")).toBe("Owner");
    expect(roleDisplayLabel("mystery" as never)).toBe("mystery");
  });

  it("builds a safe switch-workspace URL", () => {
    expect(buildSwitchWorkspaceUrl("/documents")).toBe(
      "/login?reason=workspace_switch&next=%2Fdocuments",
    );
    expect(buildSwitchWorkspaceUrl("/")).toBe("/login?reason=workspace_switch");
    expect(buildSwitchWorkspaceUrl("/login?x=1")).toBe(
      "/login?reason=workspace_switch",
    );
    expect(buildSwitchWorkspaceUrl("https://evil.test")).toBe(
      "/login?reason=workspace_switch",
    );
  });
});
