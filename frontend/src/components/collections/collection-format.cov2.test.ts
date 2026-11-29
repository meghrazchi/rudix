import { afterEach, describe, expect, it, vi } from "vitest";

import {
  CARD_ICONS,
  accessPolicyBadgeClass,
  accessPolicyDescription,
  accessPolicyIcon,
  accessPolicyLabel,
  formatRelativeDate,
  pickIcon,
  resolveCollectionCapabilities,
} from "./collection-format";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Tc = any;
const tc: Tc = (key: string, values?: { n?: number }) =>
  values ? `${key}:${values.n}` : key;

afterEach(() => vi.useRealTimers());

describe("pickIcon", () => {
  it("is stable per id and always returns a known icon", () => {
    expect(pickIcon("abc")).toBe(pickIcon("abc"));
    expect(CARD_ICONS).toContain(pickIcon("some-collection-id"));
    expect(pickIcon("")).toBe(CARD_ICONS[0]);
  });
});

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

describe("formatRelativeDate", () => {
  it("buckets by minutes, hours and days", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-10T12:00:00Z"));
    expect(formatRelativeDate("2026-01-10T11:59:30Z", tc)).toBe(
      "relativeJustNow",
    );
    expect(formatRelativeDate("2026-01-10T11:30:00Z", tc)).toBe(
      "relativeMinutesAgo:30",
    );
    expect(formatRelativeDate("2026-01-10T09:00:00Z", tc)).toBe(
      "relativeHoursAgo:3",
    );
    expect(formatRelativeDate("2026-01-07T12:00:00Z", tc)).toBe(
      "relativeDaysAgo:3",
    );
  });

  it("returns an empty string when translation throws", () => {
    const throwing: Tc = () => {
      throw new Error("bad");
    };
    expect(formatRelativeDate("2020-01-01T00:00:00Z", throwing)).toBe("");
  });
});

describe("access policy helpers", () => {
  it("maps each policy to label, description, icon and badge", () => {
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
    expect(accessPolicyIcon("org_wide")).toBe("public");
    expect(accessPolicyIcon("admin_only")).toBe("admin_panel_settings");
    expect(accessPolicyIcon("selected_roles")).toBe("group");
    expect(accessPolicyIcon("selected_members")).toBe("person_check");
    expect(accessPolicyBadgeClass("org_wide")).toContain("green");
    expect(accessPolicyBadgeClass("admin_only")).toContain("amber");
    expect(accessPolicyBadgeClass("selected_roles")).toContain("blue");
    expect(accessPolicyBadgeClass("selected_members")).toContain("violet");
  });

  it("falls back for unknown policies", () => {
    const unknown = "mystery" as never;
    expect(accessPolicyLabel(unknown, tc)).toBe("mystery");
    expect(accessPolicyDescription(unknown, tc)).toBe("");
    expect(accessPolicyIcon(unknown)).toBe("lock");
    expect(accessPolicyBadgeClass(unknown)).toContain("slate");
  });
});
