import { describe, expect, it } from "vitest";

import {
  buildSwitchWorkspaceUrl,
  orgInitials,
  orgPlanLabel,
  roleDisplayLabel,
} from "@/lib/workspace";

describe("workspace helpers", () => {
  it("derives initials from one, two or no words", () => {
    expect(orgInitials("   ")).toBe("W");
    expect(orgInitials("acme")).toBe("AC");
    expect(orgInitials("Acme Corp Ltd")).toBe("AC");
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
