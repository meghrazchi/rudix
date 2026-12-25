#!/usr/bin/env node
// Generates docs/roadmap/V1_6_0_UI_INVENTORY.md (R16-01): every route under
// src/app with its navigation entry, role and permission gates, feature flags
// and primary task. Page files are read as text; the navigation definition is
// plain data and is imported (Node strips its types).
//
//   node scripts/route-inventory.mjs           write the document
//   node scripts/route-inventory.mjs --check   fail when the document is stale
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { MOVED_ROUTES } from "../config/route-redirects.mjs";
import {
  ADMIN_GROUPS,
  NAVIGATION,
  findNavItem,
} from "../src/lib/navigation/definition.ts";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const appDir = path.join(root, "src/app");
const outPath = path.resolve(root, "../docs/roadmap/V1_6_0_UI_INVENTORY.md");

/** @param {string} dir @returns {string[]} */
function pageFiles(dir) {
  const out = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...pageFiles(full));
    else if (entry.name === "page.tsx") out.push(full);
  }
  return out.sort();
}

/**
 * URL path of a page file relative to src/app: route groups and the locale
 * segment are dropped.
 * @param {string} relFile e.g. "(app)/admin/team/page.tsx"
 * @returns {{ url: string, area: "app" | "public" }}
 */
export function routeOfPage(relFile) {
  const segments = relFile.split("/").slice(0, -1);
  const area = segments[0] === "[locale]" ? "public" : "app";
  const kept = segments.filter((s) => !/^\(.*\)$/.test(s) && s !== "[locale]");
  return { url: `/${kept.join("/")}`.replace(/\/$/, "") || "/", area };
}

/**
 * Role, permission and flag gates found in a component source.
 * @param {string} text
 */
export function gatesInSource(text) {
  const uniq = (/** @type {Iterable<string>} */ it) => [...new Set(it)].sort();
  return {
    helpers: uniq(
      [...text.matchAll(/\b(can[A-Z]\w+|isAdminLikeRole)\(/g)].map((m) => m[1]),
    ),
    permissions: uniq(
      [
        ...text.matchAll(
          /(?:hasPermission\(|permission=)\s*\{?\s*"([a-z_]+:[a-z_]+)"/g,
        ),
      ].map((m) => m[1]),
    ),
    flags: uniq([
      ...[...text.matchAll(/isEnabled\(\s*"(\w+)"/g)].map((m) => m[1]),
      ...[...text.matchAll(/\b(NEXT_PUBLIC_[A-Z_]*ENABLE[A-Z_]*)/g)].map(
        (m) => m[1],
      ),
    ]),
    forbiddenState: /ForbiddenState/.test(text),
    redirects: /\bredirect\(|router\.(replace|push)\(/.test(text),
  };
}

/** @param {string} name */
export function humanize(name) {
  const words = name
    .replace(/(Route)?Page$/, "")
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .trim();
  return words ? words[0].toUpperCase() + words.slice(1).toLowerCase() : name;
}

/**
 * First `@/components` import that is a page component (layout wrappers such
 * as PublicMarketingLayout are skipped).
 * @param {string} pageText
 * @returns {{ name: string, file: string } | null}
 */
export function pageComponent(pageText) {
  const re =
    /import\s*\{\s*(\w+)(?:\s+as\s+\w+)?\s*\}\s*from\s*"@\/components\/([^"]+)"/g;
  for (const m of pageText.matchAll(re)) {
    if (/Layout$/.test(m[1]) || /Layout$/.test(m[2])) continue;
    return {
      name: m[1],
      file: path.join(root, "src/components", `${m[2]}.tsx`),
    };
  }
  return null;
}

const read = (/** @type {string} */ f) => readFileSync(f, "utf8");
/**
 * A markdown table cell: backslashes are escaped before pipes, so a value ending in a
 * backslash cannot turn the escaping pipe into a literal one and break the row.
 * @param {string[] | string | null | undefined} v
 */
export function tableCell(v) {
  const s = Array.isArray(v) ? v.join(", ") : (v ?? "");
  return s === "" ? "-" : s.replace(/\\/g, "\\\\").replace(/\|/g, "\\|");
}

/** @typedef {import("../src/lib/navigation/definition").NavItem} NavItem */

/**
 * Who may open a page, in words.
 * @param {NavItem} item
 */
export function accessOf({ access }) {
  if (access.anyAdminPage) return "anyone with an admin page";
  return [
    access.roles?.join(", ") ?? "by permission",
    ...(access.permission ? [`and \`${access.permission}\``] : []),
  ].join(" ");
}

/**
 * Where a signed-in user can click to reach a route.
 * @param {string} url
 * @param {NavItem | null} item
 */
export function reachedFrom(url, item) {
  if (!item || item.href !== url || item.hidden) return "a link in a page";
  if (item.group === "account") return "profile menu";
  return item.area === "admin" ? "admin sidebar" : "sidebar";
}

/** Builds the markdown document. */
export function buildInventory() {
  const { nav } = JSON.parse(
    read(path.join(root, "src/i18n/messages/en.json")),
  );
  const pages = pageFiles(appDir).map((file) => {
    const rel = path.relative(appDir, file).split(path.sep).join("/");
    const pageText = read(file);
    const { url, area } = routeOfPage(rel);
    const comp = pageComponent(pageText);
    const compText = comp && existsSync(comp.file) ? read(comp.file) : "";
    const gates = gatesInSource(compText);
    gates.redirects ||= /\bredirect\(|permanentRedirect\(/.test(pageText);
    return {
      url,
      area,
      comp,
      gates,
      item: area === "app" ? findNavItem(url) : null,
    };
  });
  const appPages = pages.filter((p) => p.area === "app");
  const publicPages = pages.filter((p) => p.area === "public");
  const known = new Set(appPages.map((p) => p.url));

  const out = [];
  out.push(
    "# V1.6.0 UI inventory",
    "",
    "<!-- Generated by frontend/scripts/route-inventory.mjs. Do not edit by hand. -->",
    "",
    "Generated from the route files, `src/lib/navigation/definition.ts`, the redirects in",
    "`config/route-redirects.mjs` and the English messages. Regenerate with",
    "`npm run inventory:routes` in `frontend/`. In-page gates are read from the page component",
    "file only; gates in child components are not followed, so treat an empty gate column as",
    '"none at page level" and not as "open to everyone".',
    "",
    `- App routes (signed-in): ${appPages.length}`,
    `- Public routes: ${publicPages.length}`,
    `- App routes without a navigation entry (no route guard): ${appPages.filter((p) => !p.item).length}`,
    `- Old addresses that redirect: ${MOVED_ROUTES.length}`,
    "",
    "## 1. Navigation definition",
    "",
    "| Key | Area | Group | Href | Label | Listed | Who may open it | Purpose | Route exists |",
    "|---|---|---|---|---|---|---|---|---|",
  );
  for (const item of NAVIGATION) {
    const text = nav.items[item.key];
    const listed = item.hidden
      ? "no"
      : item.shownTo
        ? `to ${item.shownTo.join(", ")}`
        : item.flag
          ? `with flag ${item.flag}`
          : "yes";
    out.push(
      `| ${item.key} | ${item.area} | ${item.group} | \`${item.href}\` | ${tableCell(text?.label)} | ${listed} | ${tableCell(accessOf(item))} | ${tableCell(text?.description)} | ${known.has(item.href) ? "yes" : "no"} |`,
    );
  }

  out.push(
    "",
    "## 2. Signed-in routes",
    "",
    "The entry is the most specific one of the definition that covers the route; its access is the",
    "route guard. Page gates are role helpers (`canView...`), permission strings and feature flags",
    "found in the page component.",
    "",
    "| Route | Page component | Nav entry | Reached from | Who may open it | Page gates | Flags | Primary task |",
    "|---|---|---|---|---|---|---|---|",
  );
  for (const p of appPages) {
    const g = p.gates;
    const gateList = [
      ...g.helpers,
      ...g.permissions,
      ...(g.forbiddenState ? ["ForbiddenState"] : []),
      ...(g.redirects ? ["redirects"] : []),
    ];
    const own = p.item?.href === p.url ? nav.items[p.item.key] : null;
    const task =
      own?.description ?? (p.comp ? humanize(p.comp.name) : undefined);
    out.push(
      `| \`${p.url}\` | ${p.comp?.name ?? "-"} | ${p.item?.key ?? "none"} | ${reachedFrom(p.url, p.item)} | ${p.item ? tableCell(accessOf(p.item)) : "-"} | ${tableCell(gateList)} | ${tableCell(g.flags)} | ${tableCell(task)} |`,
    );
  }

  out.push("", "## 3. Admin console groups", "");
  for (const group of ADMIN_GROUPS) {
    const entries = NAVIGATION.filter((i) => i.group === group && !i.hidden);
    out.push(
      `- ${nav.groups[group]}: ${entries.map((i) => `${nav.items[i.key].label} (\`${i.href}\`)`).join(", ")}`,
    );
  }
  out.push(
    "",
    "Old addresses, redirected for one release with their query string:",
    "",
    "| Old | New |",
    "|---|---|",
    ...MOVED_ROUTES.map(([from, to]) => `| \`${from}\` | \`${to}\` |`),
  );

  const byComponent = new Map();
  for (const p of appPages) {
    if (!p.comp) continue;
    byComponent.set(p.comp.name, [
      ...(byComponent.get(p.comp.name) ?? []),
      p.url,
    ]);
  }
  const shared = [...byComponent].filter(([, urls]) => urls.length > 1);
  out.push("", "## 4. Routes sharing one page component", "");
  if (shared.length === 0) out.push("None.");
  for (const [name, urls] of shared) {
    out.push(`- ${name}: ${urls.map((u) => `\`${u}\``).join(", ")}`);
  }

  out.push(
    "",
    "## 5. Public routes",
    "",
    "| Route | Page component | Redirects |",
    "|---|---|---|",
  );
  for (const p of publicPages) {
    out.push(
      `| \`${p.url}\` | ${p.comp?.name ?? "-"} | ${p.gates.redirects ? "yes" : "no"} |`,
    );
  }
  out.push("");
  return out.join("\n");
}

/**
 * @param {string[]} argv
 * @param {string} [target]
 * @returns {number} process exit code
 */
export function runCli(argv, target = outPath) {
  const text = buildInventory();
  if (argv.includes("--check")) {
    const current = existsSync(target) ? read(target) : "";
    if (current !== text) {
      console.error(
        `${path.relative(root, target)} is stale. Run "npm run inventory:routes".`,
      );
      return 1;
    }
    console.log("inventory:routes ok");
    return 0;
  }
  writeFileSync(target, text);
  console.log(`Wrote ${path.relative(root, target)}`);
  return 0;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  process.exit(runCli(process.argv.slice(2)));
}
