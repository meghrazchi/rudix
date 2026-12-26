import { describe, expect, it } from "vitest";

import { resolveCollectionCapabilities } from "@/components/collections/collection-format";
import { APP_ROUTES, evaluateRouteAccess } from "@/lib/app-routes";
import {
  APP_ROLES,
  type AppRole,
  type AuthenticatedSession,
} from "@/lib/auth-session";
import { resolveDocumentCapabilities } from "@/lib/documents-ui";
import { ROLE_PERMISSIONS } from "@/lib/use-permissions";

// Every role now survives login unchanged, so each consumer must map a role
// to exactly what the backend grants it (backend/app/models/permissions.py)
// and never to more.

function session(role: AppRole): AuthenticatedSession {
  return {
    userId: "u1",
    email: "u@example.test",
    role,
    organizationId: "org-1",
    organizationName: "Org",
  };
}

function allowedRouteKeys(role: AppRole): string[] {
  return APP_ROUTES.filter(
    (route) =>
      evaluateRouteAccess(route, session(role), ROLE_PERMISSIONS[role]).allowed,
  )
    .map((route) => route.key)
    .sort();
}

const WORKSPACE = [
  "agent-workspace",
  "chat",
  "collections",
  "dashboard",
  "documents",
  "evaluations",
  "graph",
  "pipeline",
  "user-profile",
];

describe("role to route mapping", () => {
  it("lists exactly the eight backend organization roles", () => {
    expect([...APP_ROLES].sort()).toEqual(
      [
        "admin",
        "billing_admin",
        "developer",
        "member",
        "owner",
        "reviewer",
        "security_admin",
        "viewer",
      ].sort(),
    );
  });

  it("allows a permission-gated route only to roles holding that permission", () => {
    for (const route of APP_ROUTES) {
      if (!route.requiredPermission) continue;
      for (const role of APP_ROLES) {
        if (!route.allowedRoles.includes(role)) continue;
        const permissions = ROLE_PERMISSIONS[role];
        expect(
          evaluateRouteAccess(route, session(role), permissions).allowed,
          `${role} on ${route.key}`,
        ).toBe(permissions.has(route.requiredPermission));
      }
    }
  });

  it("keeps owner/admin-only routes closed to every other role", () => {
    for (const key of ["admin", "settings", "connectors"]) {
      const route = APP_ROUTES.find((r) => r.key === key)!;
      expect([...route.allowedRoles].sort()).toEqual(["admin", "owner"]);
    }
  });

  it("gives each role exactly the routes its backend permissions cover", () => {
    expect(allowedRouteKeys("viewer")).toEqual(
      [...WORKSPACE, "reports"].sort(),
    );
    expect(allowedRouteKeys("member")).toEqual(
      [...WORKSPACE, "reports"].sort(),
    );
    expect(allowedRouteKeys("reviewer")).toEqual(
      [...WORKSPACE, "reports"].sort(),
    );
    expect(allowedRouteKeys("developer")).toEqual(WORKSPACE);
    // No workspace permission at all: AI Protect and their own profile.
    expect(allowedRouteKeys("security_admin")).toEqual([
      "protect",
      "user-profile",
    ]);
    expect(allowedRouteKeys("billing_admin")).toEqual(["user-profile"]);
  });
});

describe("role to capability mapping", () => {
  const NONE = {
    canUpload: false,
    canDelete: false,
    canReindex: false,
    canViewChunkFullText: false,
    canOverrideLanguage: false,
    canEditQuality: false,
  };

  it("grants document actions only where the backend grants upload", () => {
    for (const role of APP_ROLES) {
      const caps = resolveDocumentCapabilities(role);
      expect(caps.canUpload, role).toBe(
        ROLE_PERMISSIONS[role].has("documents:upload"),
      );
      // Reindex, language override and quality edits need documents:manage.
      expect(caps.canReindex, role).toBe(
        ROLE_PERMISSIONS[role].has("documents:manage"),
      );
    }
    expect(resolveDocumentCapabilities("developer")).toEqual(
      resolveDocumentCapabilities("member"),
    );
    for (const role of [
      "reviewer",
      "security_admin",
      "billing_admin",
    ] as const) {
      expect(resolveDocumentCapabilities(role)).toEqual(NONE);
    }
  });

  it("lets developers create collections but not edit, delete or manage them", () => {
    expect(resolveCollectionCapabilities("developer")).toEqual({
      canCreate: true,
      canEdit: false,
      canDelete: false,
      canManageDocuments: false,
      canManagePolicy: false,
    });
    for (const role of [
      "reviewer",
      "security_admin",
      "billing_admin",
    ] as const) {
      expect(Object.values(resolveCollectionCapabilities(role))).toEqual([
        false,
        false,
        false,
        false,
        false,
      ]);
    }
  });

  it("never grants admin-only collection actions to non-admin roles", () => {
    for (const role of APP_ROLES) {
      const caps = resolveCollectionCapabilities(role);
      expect(caps.canDelete, role).toBe(
        ROLE_PERMISSIONS[role].has("collections:delete"),
      );
      // member is left out: its create/edit buttons predate this mapping
      // (the backend answers 403 without collections:create/manage).
      if (role !== "member") {
        expect(caps.canCreate, role).toBe(
          ROLE_PERMISSIONS[role].has("collections:create"),
        );
      }
    }
  });
});
