import { existsSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { MOVED_ROUTES } from "../../../config/route-redirects.mjs";

import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";
import {
  APP_ROLES,
  type AppRole,
  type AuthenticatedSession,
} from "@/lib/auth-session";
import { denyReason, findNavItem } from "@/lib/navigation/access";
import {
  ADMIN_GROUPS,
  NAVIGATION,
  USER_GROUPS,
} from "@/lib/navigation/definition";
import before from "@/lib/navigation/route-access.develop.json";

const APP_DIR = path.resolve(process.cwd(), "src/app/(app)");
const LOCALES = { ar, de, en, es, fa, fr };

/** Address a route of the previous release ends at. */
function movedTo(route: string): string {
  const pattern = route.replace(/\[(\w+)\]/g, ":$1");
  const rule = MOVED_ROUTES.find(([from]) => from === pattern);
  return rule ? rule[1].split("?")[0] : route;
}

function sessionFor(role: AppRole): AuthenticatedSession {
  return {
    userId: "u1",
    email: "u@x.test",
    role,
    organizationId: "org-1",
    organizationName: "Org",
  };
}

/** Roles that can open a path with the permissions of their built-in role. */
function rolesFor(href: string): AppRole[] {
  const item = findNavItem(href);
  if (!item) return [...APP_ROLES];
  return APP_ROLES.filter(
    (role) => denyReason(item, sessionFor(role)) === null,
  );
}

describe("navigation definition", () => {
  it("has one page file per entry", () => {
    for (const { key, href } of NAVIGATION) {
      expect(existsSync(path.join(APP_DIR, href, "page.tsx")), key).toBe(true);
    }
  });

  it("uses each key once and only known groups", () => {
    const keys = NAVIGATION.map((item) => item.key);
    expect(new Set(keys).size).toBe(keys.length);
    const listed = new Set<string>([
      ...USER_GROUPS,
      ...ADMIN_GROUPS,
      "overview",
      "account",
    ]);
    for (const { key, group } of NAVIGATION) {
      expect(listed.has(group), key).toBe(true);
    }
  });

  it.each(Object.entries(LOCALES))("has every text in %s", (_locale, all) => {
    const { items, groups } = all.nav as {
      items: Record<string, Record<string, string>>;
      groups: Record<string, string>;
    };
    expect(Object.keys(items).sort()).toEqual(
      NAVIGATION.map((item) => item.key).sort(),
    );
    for (const { key, group } of NAVIGATION) {
      expect(groups[group], group).toBeTruthy();
      for (const field of ["label", "description", "synonyms"]) {
        expect(typeof items[key][field], `${key}.${field}`).toBe("string");
      }
    }
  });
});

describe("moved routes", () => {
  it("ends at a page, in one step", () => {
    const sources = new Set(MOVED_ROUTES.map(([from]) => from));
    for (const [from, to] of MOVED_ROUTES) {
      const target = to
        .split("?")[0]
        .replace(":providerKey", "[providerKey]")
        .replace(":connectionId", "[connectionId]");
      expect(existsSync(path.join(APP_DIR, target, "page.tsx")), from).toBe(
        true,
      );
      expect(sources.has(to.split("?")[0]), from).toBe(false);
    }
  });

  it("opens every tab a redirect names", () => {
    const tabs = en.nav.tabs as Record<string, Record<string, string>>;
    for (const [from, to] of MOVED_ROUTES) {
      const tab = new URLSearchParams(to.split("?")[1]).get("tab");
      if (!tab) continue;
      const key = findNavItem(to)?.key ?? "";
      expect(Object.keys(tabs[key] ?? {}), from).toContain(tab);
    }
  });
});

describe("access compared with the previous release", () => {
  // Every difference is listed with its reason; anything else fails.
  const CHANGES: Record<string, { added?: AppRole[]; removed?: AppRole[] }> = {
    // Narrow roles reach the admin pages their backend permission covers.
    "/admin": {
      added: ["reviewer", "developer", "security_admin", "billing_admin"],
    },
    "/admin/access-debugger": { added: ["security_admin"] },
    "/admin/permissions-access": { added: ["security_admin"] },
    "/admin/team": { added: ["security_admin"] },
    "/admin/feedback-review": { added: ["reviewer"] },
    "/admin/api-keys": { added: ["developer"] },
    "/admin/service-accounts": { added: ["developer"] },
    "/admin/webhooks": { added: ["developer"] },
    // Read-only list of the sources a person may already ask in.
    "/connectors": { added: ["member", "viewer", "reviewer", "developer"] },
    // Only a redirect: every tab checks its own page.
    "/settings": {
      added: [
        "member",
        "viewer",
        "reviewer",
        "developer",
        "security_admin",
        "billing_admin",
      ],
    },
    // The backend answers these roles with 403.
    "/knowledge": { removed: ["security_admin", "billing_admin"] },
  };

  it.each(Object.entries(before as Record<string, AppRole[]>))(
    "%s",
    (route, roles) => {
      const { added = [], removed = [] } = CHANGES[route] ?? {};
      const expected = [...roles, ...added].filter(
        (role) => !removed.includes(role),
      );
      expect(rolesFor(movedTo(route)).sort()).toEqual(
        [...new Set(expected)].sort(),
      );
    },
  );

  it("lists no change for a route that did not exist", () => {
    for (const route of Object.keys(CHANGES)) {
      expect(before).toHaveProperty([route]);
    }
  });
});
