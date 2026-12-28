import { describe, expect, it } from "vitest";

import {
  accessPolicyDescription,
  accessPolicyLabel,
  resolveCollectionCapabilities,
} from "./collection-format";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Tc = any;
const tc: Tc = (key: string, values?: { n?: number }) =>
  values ? `${key}:${values.n}` : key;

describe("resolveCollectionCapabilities", () => {
  it("grants everything to owners and admins", () => {
    for (const role of ["owner", "admin"] as const) {
      expect(resolveCollectionCapabilities(role)).toEqual({
        canCreate: true,
        canEdit: true,
        canDelete: true,
        canManageDocuments: true,
        canManagePolicy: true,
      });
    }
  });

  it("lets members edit but not delete or manage policy", () => {
    expect(resolveCollectionCapabilities("member")).toEqual({
      canCreate: true,
      canEdit: true,
      canDelete: false,
      canManageDocuments: true,
      canManagePolicy: false,
    });
  });

  it("grants nothing to viewers or unknown roles", () => {
    for (const role of ["viewer", undefined] as const) {
      expect(Object.values(resolveCollectionCapabilities(role))).toEqual([
        false,
        false,
        false,
        false,
        false,
      ]);
    }
  });
});

describe("access policy helpers", () => {
  it("maps each policy to label, description", () => {
    expect(accessPolicyLabel("org_wide", tc)).toBe("policyLabelOrgWide");
    expect(accessPolicyLabel("admin_only", tc)).toBe("policyLabelAdminOnly");
    expect(accessPolicyLabel("selected_roles", tc)).toBe(
      "policyLabelSelectedRoles",
    );
    expect(accessPolicyLabel("selected_members", tc)).toBe(
      "policyLabelSelectedMembers",
    );
    expect(accessPolicyDescription("org_wide", tc)).toBe("policyDescOrgWide");
    expect(accessPolicyDescription("admin_only", tc)).toBe(
      "policyDescAdminOnly",
    );
    expect(accessPolicyDescription("selected_roles", tc)).toBe(
      "policyDescSelectedRoles",
    );
    expect(accessPolicyDescription("selected_members", tc)).toBe(
      "policyDescSelectedMembers",
    );
  });

  it("falls back for unknown policies", () => {
    const unknown = "mystery" as never;
    expect(accessPolicyLabel(unknown, tc)).toBe("mystery");
    expect(accessPolicyDescription(unknown, tc)).toBe("");
  });
});
