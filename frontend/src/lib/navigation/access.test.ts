import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AppRole, AuthenticatedSession } from "@/lib/auth-session";
import {
  denyReason,
  findNavItem,
  groupNavItems,
  landingPath,
  resolveAuthenticatedNavigationTarget,
  resolveProtectedRouteRedirect,
  visibleNavItems,
} from "@/lib/navigation/access";
import { navItem } from "@/lib/navigation/definition";
import { ROLE_PERMISSIONS } from "@/lib/role-permissions";

function session(
  role: AppRole = "member",
  over: Partial<AuthenticatedSession> = {},
): AuthenticatedSession {
  return {
    userId: "u1",
    email: "u@x.test",
    role,
    organizationId: "org-1",
    organizationName: "Org",
    accessToken: "tok",
    ...over,
  };
}

const signedIn = (value: AuthenticatedSession) =>
  ({ status: "authenticated", session: value }) as const;

beforeEach(() => vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "app"));
afterEach(() => vi.unstubAllEnvs());

describe("page of a path", () => {
  it.each([
    ["", null],
    ["/", null],
    ["/documentsX", null],
    ["/nope/documents", null],
    ["/documents/?tab=1", "documents"],
    ["/documents///", "documents"],
    ["/documents/doc-1#p2", "documents"],
    ["/evaluations", "evaluations"],
    ["/evaluations/sets/s1", "evaluations"],
    ["/evaluations/runs/r1", "evaluationRuns"],
    ["/evaluations/calibration", "evaluationRuns"],
    ["/evaluations/schedules", "evaluationSchedules"],
    ["/evaluations/ab-tests", "abTests"],
    ["/user/anything", "profile"],
    ["/connectors", "connectors"],
    ["/connectors/new/jira", "manageConnectors"],
    ["/connectors/conn-1", "manageConnectors"],
    ["/admin", "adminOverview"],
    ["/admin/", "adminOverview"],
    ["/admin/unknown", "adminFallback"],
    ["/admin/organization", "organizationProfile"],
    ["/admin/organization/billing", "billing"],
    ["/admin/security/unknown", "adminFallback"],
  ])("%s belongs to %s", (path, key) => {
    expect(findNavItem(path)?.key ?? null).toBe(key);
  });
});

describe("access to a page", () => {
  it("needs a session", () => {
    expect(denyReason(navItem("chat"), null)).toBe("unauthenticated");
  });

  it("needs an organization unless app sign-in can resolve one from the token", () => {
    const blank = session("member", { organizationId: "  " });
    expect(denyReason(navItem("insights"), blank)).toBeNull();
    // A refresh token alone cannot resolve one.
    const noToken = session("member", {
      organizationId: null,
      accessToken: " ",
      refreshToken: "refresh",
    });
    expect(denyReason(navItem("insights"), noToken)).toBe(
      "organization_required",
    );
    expect(denyReason(navItem("profile"), noToken)).toBeNull();

    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "dev");
    expect(denyReason(navItem("insights"), blank)).toBe(
      "organization_required",
    );
  });

  it("checks the role, then the permission", () => {
    expect(denyReason(navItem("models"), session("viewer"))).toBe(
      "insufficient_role",
    );
    expect(denyReason(navItem("models"), session("owner"))).toBeNull();
    expect(denyReason(navItem("graph"), session(), new Set())).toBe(
      "insufficient_permission",
    );
    expect(
      denyReason(navItem("graph"), session(), new Set(["graph:view"])),
    ).toBeNull();
    // Without an answer from the backend the role's own set counts.
    expect(denyReason(navItem("graph"), session())).toBeNull();
    expect(denyReason(navItem("billing"), session("member"), null)).toBe(
      "insufficient_permission",
    );
  });

  it("opens the admin overview with any admin page, custom roles included", () => {
    expect(denyReason(navItem("adminOverview"), session("member"))).toBe(
      "insufficient_role",
    );
    expect(
      denyReason(
        navItem("adminOverview"),
        session("member"),
        new Set(["webhooks:list"]),
      ),
    ).toBeNull();
  });
});

describe("listed pages", () => {
  const keys = (over: Parameters<typeof visibleNavItems>[0]) =>
    visibleNavItems(over).map((item) => item.key);

  it("leaves out what a person cannot open, and hidden entries", () => {
    expect(keys({ session: null })).toEqual([]);
    const member = keys({ session: session() });
    expect(member).not.toContain("models");
    expect(member).not.toContain("settings");
    expect(member).toContain("reports");
  });

  it("lists quality pages only for those who work on quality", () => {
    expect(keys({ session: session("member") })).not.toContain("pipeline");
    expect(keys({ session: session("reviewer") })).toContain("pipeline");
    // The link still opens for everyone in the workspace.
    expect(denyReason(navItem("pipeline"), session("member"))).toBeNull();
  });

  it("offers agent tasks to every role that may run agents", () => {
    // Mirrors `agents:use` in backend/app/models/permissions.py.
    for (const [role, permissions] of Object.entries(ROLE_PERMISSIONS)) {
      const mayRun = permissions.has("agents:use");
      const as = session(role as AppRole);
      expect(keys({ session: as }).includes("agentTasks"), role).toBe(mayRun);
      expect(denyReason(navItem("agentTasks"), as) === null, role).toBe(mayRun);
    }
    expect(ROLE_PERMISSIONS.reviewer.has("agents:use")).toBe(true);
    expect(ROLE_PERMISSIONS.developer.has("agents:use")).toBe(true);
  });

  it("hides a page only when its flag is known to be off", () => {
    expect(keys({ session: session(), flags: {} })).toContain("graph");
    expect(
      keys({ session: session(), flags: { graph_explorer: true } }),
    ).toContain("graph");
    expect(
      keys({ session: session(), flags: { graph_explorer: false } }),
    ).not.toContain("graph");
  });

  it("lists a page that starts off only once its flag is known to be on", () => {
    const list = (automations?: boolean) =>
      keys({
        session: session("admin"),
        flags: automations === undefined ? {} : { automations },
      });
    expect(list()).not.toContain("automations");
    expect(list(false)).not.toContain("automations");
    expect(list(true)).toEqual(
      expect.arrayContaining(["automations", "automationSettings"]),
    );
    // Like the server: a reviewer may not have automations.
    expect(
      keys({ session: session("reviewer"), flags: { automations: true } }),
    ).not.toContain("automations");
  });

  it("groups by area in sidebar order without empty groups", () => {
    const items = visibleNavItems({ session: session("developer") });
    expect(groupNavItems(items, "user").map((entry) => entry.group)).toEqual([
      "chat",
      "connectors",
      "library",
      "savedAnswers",
      "agentTasks",
      "insights",
      "quality",
    ]);
    expect(groupNavItems(items, "admin").map((entry) => entry.group)).toEqual([
      "developers",
    ]);
  });
});

describe("first page after sign-in", () => {
  it.each([
    ["member", null, "/chat"],
    ["member", "/documents", "/documents"],
    ["member", "/insights", "/insights"],
    // The former default, a page without access, unknown and hidden pages.
    ["member", "/dashboard", "/chat"],
    ["member", "/admin/ai/models", "/chat"],
    ["member", "https://evil.test", "/chat"],
    ["owner", "/settings", "/chat"],
    ["security_admin", null, "/admin/people/members"],
    ["billing_admin", null, "/admin/organization/billing"],
  ] as const)("%s who chose %s starts on %s", (role, preferred, expected) => {
    expect(landingPath(session(role), preferred)).toBe(expected);
  });

  it("falls back to the profile, or to onboarding without an organization", () => {
    expect(landingPath(session("member"), null, new Set())).toBe(
      "/user/profile",
    );
    expect(
      landingPath(
        session("member", { organizationId: null, accessToken: null }),
        "/user/profile",
      ),
    ).toBe("/organization-onboarding");
  });
});

describe("route guard", () => {
  it("lets unknown paths and a loading session through", () => {
    expect(
      resolveProtectedRouteRedirect("/unknown", {
        status: "unauthenticated",
        session: null,
      }),
    ).toBeNull();
    expect(
      resolveProtectedRouteRedirect("/chat", {
        status: "loading",
        session: null,
      }),
    ).toBeNull();
  });

  it("sends people to login, onboarding, forbidden or their own first page", () => {
    expect(
      resolveProtectedRouteRedirect("/insights/", {
        status: "unauthenticated",
        session: null,
      }),
    ).toBe("/login?next=%2Finsights");
    expect(
      resolveProtectedRouteRedirect(
        "/insights",
        signedIn(
          session("member", { organizationId: null, accessToken: null }),
        ),
      ),
    ).toBe("/organization-onboarding");
    for (const path of ["/admin", "/admin/insights/usage", "/connectors/new/x"])
      expect(
        resolveProtectedRouteRedirect(path, signedIn(session())),
        path,
      ).toBe("/forbidden");
    expect(
      resolveProtectedRouteRedirect(
        "/chat",
        signedIn(session("billing_admin")),
      ),
    ).toBe("/admin/organization/billing");
    expect(
      resolveProtectedRouteRedirect("/documents", signedIn(session())),
    ).toBeNull();
  });
});

describe("target after sign-in", () => {
  it("keeps the asked page with its query when it opens", () => {
    for (const target of ["/documents?x=1", "/chat?session_id=s1", "/other/"])
      expect(resolveAuthenticatedNavigationTarget(target, session())).toBe(
        target,
      );
  });

  it("replaces a page that does not open", () => {
    expect(
      resolveAuthenticatedNavigationTarget(
        "/admin/ai/models?tab=keys",
        session(),
      ),
    ).toBe("/forbidden");
    expect(
      resolveAuthenticatedNavigationTarget(
        "/documents/?tab=all",
        null as unknown as AuthenticatedSession,
      ),
    ).toBe("/login?next=%2Fdocuments");
  });
});
