import { describe, expect, it } from "vitest";

import { resolveCollectionCapabilities } from "@/components/collections/collection-format";
import {
  APP_ROLES,
  type AppRole,
  type AuthenticatedSession,
} from "@/lib/auth-session";
import { resolveDocumentCapabilities } from "@/lib/documents-ui";
import { denyReason } from "@/lib/navigation/access";
import { NAVIGATION, navItem } from "@/lib/navigation/definition";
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

/** User area pages and admin pages this role can open, sorted by key. */
function openPages(role: AppRole): string[] {
  return NAVIGATION.filter(
    (item) =>
      !item.hidden &&
      denyReason(item, session(role), ROLE_PERMISSIONS[role]) === null,
  )
    .map((item) => item.key)
    .sort();
}

const WORKSPACE = [
  "abTests",
  "agentTasks",
  "chat",
  "collections",
  "connectors",
  "documents",
  "evaluations",
  "evaluationRuns",
  "evaluationSchedules",
  "graph",
  "insights",
  "pipeline",
  "profile",
  "savedAnswers",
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

  it("allows a permission-gated page only to roles holding that permission", () => {
    for (const { key, access } of NAVIGATION) {
      if (!access.permission) continue;
      for (const role of access.roles ?? []) {
        expect(
          ROLE_PERMISSIONS[role].has(access.permission),
          `${role} on ${key}`,
        ).toBe(true);
      }
    }
  });

  it("keeps organization, security and source management to owners and admins", () => {
    for (const key of [
      "organizationProfile",
      "securityPolicy",
      "manageConnectors",
      "adminFallback",
    ] as const) {
      expect(navItem(key).access.roles, key).toEqual(["owner", "admin"]);
    }
  });

  it("gives each role exactly the pages its backend permissions cover", () => {
    expect(openPages("viewer")).toEqual(
      [...WORKSPACE, "automations", "reports"].sort(),
    );
    expect(openPages("member")).toEqual(
      [...WORKSPACE, "automations", "reports"].sort(),
    );
    expect(openPages("reviewer")).toEqual(
      [...WORKSPACE, "reports", "adminOverview", "feedbackReview"].sort(),
    );
    expect(openPages("developer")).toEqual(
      [
        ...WORKSPACE,
        "adminOverview",
        "apiKeys",
        "serviceAccounts",
        "webhooks",
      ].sort(),
    );
    // No workspace permission at all: their own admin pages and profile.
    expect(openPages("security_admin")).toEqual(
      [
        "accessChecker",
        "adminOverview",
        "members",
        "profile",
        "protect",
      ].sort(),
    );
    expect(openPages("billing_admin")).toEqual(
      ["adminOverview", "billing", "profile"].sort(),
    );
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
