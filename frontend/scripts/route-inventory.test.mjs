// @vitest-environment node
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it, vi } from "vitest";

import {
  accessOf,
  buildInventory,
  gatesInSource,
  humanize,
  pageComponent,
  reachedFrom,
  routeOfPage,
  runCli,
  tableCell,
} from "./route-inventory.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));

describe("routeOfPage", () => {
  it("drops route groups and the locale segment", () => {
    expect(routeOfPage("(app)/admin/team/page.tsx")).toEqual({
      url: "/admin/team",
      area: "app",
    });
    expect(routeOfPage("[locale]/(public)/pricing/page.tsx")).toEqual({
      url: "/pricing",
      area: "public",
    });
    expect(routeOfPage("[locale]/(public)/page.tsx")).toEqual({
      url: "/",
      area: "public",
    });
    expect(routeOfPage("(app)/reports/[section]/page.tsx").url).toBe(
      "/reports/[section]",
    );
  });
});

describe("accessOf", () => {
  it("puts roles, permission and the admin rule in words", () => {
    expect(accessOf({ access: { roles: ["owner", "admin"] } })).toBe(
      "owner, admin",
    );
    expect(accessOf({ access: { permission: "roles:view" } })).toBe(
      "by permission and `roles:view`",
    );
    expect(accessOf({ access: { anyAdminPage: true } })).toBe(
      "anyone with an admin page",
    );
  });
});

describe("reachedFrom", () => {
  const item = { href: "/x", area: "user", group: "chat" };

  it("names the place that lists the page", () => {
    expect(reachedFrom("/x", item)).toBe("sidebar");
    expect(reachedFrom("/x", { ...item, area: "admin" })).toBe("admin sidebar");
    expect(reachedFrom("/x", { ...item, group: "account" })).toBe(
      "profile menu",
    );
  });

  it("falls back to a link for pages that no list shows", () => {
    expect(reachedFrom("/x/1", item)).toBe("a link in a page");
    expect(reachedFrom("/x", { ...item, hidden: true })).toBe(
      "a link in a page",
    );
    expect(reachedFrom("/x", null)).toBe("a link in a page");
  });
});

describe("gatesInSource", () => {
  it("finds helpers, permissions, flags and states", () => {
    const gates = gatesInSource(`
      canViewAdminUsage(role); isAdminLikeRole(role);
      hasPermission("roles:view"); <PermissionGate permission="billing:view">
      isEnabled("agents"); process.env.NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED;
      <ForbiddenState /> router.replace("/x");
    `);
    expect(gates).toEqual({
      helpers: ["canViewAdminUsage", "isAdminLikeRole"],
      permissions: ["billing:view", "roles:view"],
      flags: ["NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED", "agents"],
      forbiddenState: true,
      redirects: true,
    });
  });

  it("reports no gates for plain source", () => {
    expect(gatesInSource("const a = 1;")).toEqual({
      helpers: [],
      permissions: [],
      flags: [],
      forbiddenState: false,
      redirects: false,
    });
  });
});

describe("humanize", () => {
  it("turns component names into task text", () => {
    expect(humanize("AdminAuditLogsPage")).toBe("Admin audit logs");
    expect(humanize("AdminTeamRoutePage")).toBe("Admin team");
    expect(humanize("Page")).toBe("Page");
  });
});

describe("generated inventory", () => {
  it("is deterministic and matches docs/roadmap/V1_6_0_UI_INVENTORY.md", () => {
    const text = buildInventory();
    expect(buildInventory()).toBe(text);
    const committed = readFileSync(
      path.resolve(here, "../../docs/roadmap/V1_6_0_UI_INVENTORY.md"),
      "utf8",
    );
    expect(committed).toBe(text);
  });

  it("lists admin groups, moved routes and a guard for every app route", () => {
    const text = buildInventory();
    expect(text).toContain("## 3. Admin console groups");
    expect(text).toContain("| `/admin/team` | `/admin/people/members` |");
    // Only the component gallery, which exists in development builds.
    expect(text).toContain(
      "- App routes without a navigation entry (no route guard): 1",
    );
    expect(text).toContain("| `/dev/components` | - | none |");
  });
});

describe("pageComponent", () => {
  it("skips layout wrappers and returns the page component", () => {
    const text = `import { PublicMarketingLayout } from "@/components/public/PublicMarketingLayout";
import { InternalKnowledgeSolutionPage } from "@/components/public/pages/InternalKnowledgeSolutionPage";`;
    expect(pageComponent(text)?.name).toBe("InternalKnowledgeSolutionPage");
  });

  it("returns null without a component import", () => {
    expect(pageComponent(`import { x } from "@/lib/x";`)).toBeNull();
  });
});

describe("runCli", () => {
  const target = path.join(mkdtempSync(path.join(os.tmpdir(), "inv-")), "o.md");

  it("writes, then reports fresh, then stale", () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(runCli([], target)).toBe(0);
    expect(runCli(["--check"], target)).toBe(0);
    writeFileSync(target, "old");
    expect(runCli(["--check"], target)).toBe(1);
    expect(runCli(["--check"], target + ".missing")).toBe(1);
    expect(err).toHaveBeenCalledTimes(2);
    log.mockRestore();
    err.mockRestore();
  });
});

describe("CLI entry", () => {
  it("exits 0 when run directly with --check on a fresh inventory", () => {
    const script = fileURLToPath(
      new URL("./route-inventory.mjs", import.meta.url),
    );
    const result = spawnSync(process.execPath, [script, "--check"], {
      encoding: "utf8",
    });
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("inventory:routes ok");
  });
});

describe("tableCell", () => {
  it("escapes backslashes before pipes and joins lists", () => {
    expect(tableCell(undefined)).toBe("-");
    expect(tableCell([])).toBe("-");
    expect(tableCell(["owner", "admin"])).toBe("owner, admin");
    expect(tableCell("a|b")).toBe("a\\|b");
    expect(tableCell("C:\\path")).toBe("C:\\\\path");
    // A trailing backslash must not swallow the escape of the following pipe.
    expect(tableCell("x\\|y")).toBe("x\\\\\\|y");
  });
});
