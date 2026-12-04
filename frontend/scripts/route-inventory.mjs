#!/usr/bin/env node
// Generates docs/roadmap/V1_6_0_UI_INVENTORY.md (R16-01): every route under
// src/app with its navigation entry, role and permission gates, feature flags
// and primary task. Everything is read from source text, nothing is executed.
//
//   node scripts/route-inventory.mjs           write the document
//   node scripts/route-inventory.mjs --check   fail when the document is stale
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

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
 * Role constants and APP_ROUTES entries of src/lib/app-routes.ts.
 * @param {string} text
 */
export function parseAppRoutes(text) {
  const constants = {};
  for (const m of text.matchAll(
    /const (\w+_ROLES): AppRole\[\] = \[([^\]]*)\];/g,
  )) {
    constants[m[1]] = m[2];
  }
  const expand = (/** @type {string} */ list) => {
    const roles = [];
    for (const part of list.split(",").map((p) => p.trim())) {
      if (!part) continue;
      const spread = part.match(/^\.\.\.(\w+)$/);
      if (spread) roles.push(...expand(constants[spread[1]] ?? ""));
      else roles.push(part.replace(/"/g, ""));
    }
    return roles;
  };
  const start = text.indexOf("export const APP_ROUTES");
  const body = start === -1 ? "" : text.slice(start);
  const routes = [];
  for (const block of body.split(/\n  \{\n/).slice(1)) {
    const field = (/** @type {string} */ name) =>
      block.match(new RegExp(`${name}:\\s*"([^"]*)"`))?.[1] ?? null;
    const prefixes = block.match(/matchPrefixes:\s*\[([^\]]*)\]/)?.[1] ?? "";
    const rolesRaw = block.match(/allowedRoles:\s*(\[[^\]]*\]|\w+)/)?.[1] ?? "";
    const rolesList = rolesRaw.startsWith("[")
      ? rolesRaw.slice(1, -1)
      : `...${rolesRaw}`;
    const description =
      block.match(/description:\s*\n?\s*"([^"]*)"/)?.[1] ?? "";
    routes.push({
      key: field("key"),
      href: field("href"),
      label: field("label"),
      description,
      matchPrefixes: [...prefixes.matchAll(/"([^"]*)"/g)].map((p) => p[1]),
      allowedRoles: expand(rolesList),
      requiredPermission: field("requiredPermission"),
      hideInNav: /hideInNav:\s*true/.test(block),
    });
  }
  return routes;
}

/**
 * Section and card order of the admin landing page.
 * @param {string} text AdminLandingPage.tsx source
 */
export function parseAdminLanding(text) {
  const cards = [];
  let section = null;
  const token = /sectionKey="(\w+)"|cardKey="(\w+)"\s+href="([^"]+)"/g;
  for (const m of text.matchAll(token)) {
    if (m[1]) section = m[1];
    else cards.push({ section, cardKey: m[2], href: m[3] });
  }
  return cards;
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

/** @param {string} url @param {ReturnType<typeof parseAppRoutes>} routes */
function navMeta(url, routes) {
  return (
    routes.find((r) =>
      r.matchPrefixes.some((p) => url === p || url.startsWith(`${p}/`)),
    ) ?? null
  );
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

/**
 * Where a signed-in user can click to reach a route.
 * @param {string} url
 * @param {ReturnType<typeof navMeta>} meta
 * @param {Map<string, { section: string | null, title: string }>} landing
 */
function reachedFrom(url, meta, landing) {
  const via = [];
  if (meta && !meta.hideInNav && meta.href === url) via.push("sidebar");
  if (url === "/admin" || url === "/settings" || url === "/user/profile")
    via.push("profile menu");
  const card = landing.get(url);
  if (card) via.push(`admin landing (${card.section})`);
  return via.length ? via.join(", ") : "none (deep link only)";
}

/** Builds the markdown document. */
export function buildInventory() {
  const routes = parseAppRoutes(read(path.join(root, "src/lib/app-routes.ts")));
  const messages = JSON.parse(
    read(path.join(root, "src/i18n/messages/en.json")),
  );
  const cardTitles = messages.adminLanding?.cards ?? {};
  const sectionTitles = messages.adminLanding?.sections ?? {};
  const landingCards = parseAdminLanding(
    read(path.join(root, "src/components/admin/AdminLandingPage.tsx")),
  );
  const landing = new Map(
    landingCards.map((c) => [
      c.href,
      {
        section: sectionTitles[c.section] ?? c.section,
        title: cardTitles[c.cardKey] ?? c.cardKey,
      },
    ]),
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
      meta: area === "app" ? navMeta(url, routes) : null,
    };
  });
  const appPages = pages.filter((p) => p.area === "app");
  const publicPages = pages.filter((p) => p.area === "public");

  const out = [];
  out.push(
    "# V1.6.0 UI inventory",
    "",
    "<!-- Generated by frontend/scripts/route-inventory.mjs. Do not edit by hand. -->",
    "",
    "Generated from source text (route files, `src/lib/app-routes.ts`, the admin landing",
    "page and the English message file). Regenerate with `npm run inventory:routes` in",
    "`frontend/`. In-page gates are read from the page component file only; gates in",
    'child components are not followed, so treat an empty gate column as "none at page',
    'level" and not as "open to everyone".',
    "",
    `- App routes (signed-in): ${appPages.length}`,
    `- Public routes: ${publicPages.length}`,
    `- App routes with no entry in \`APP_ROUTES\` (no route-level role guard): ${appPages.filter((p) => !p.meta).length}`,
    `- App routes reachable only by typing the URL: ${appPages.filter((p) => reachedFrom(p.url, p.meta, landing) === "none (deep link only)").length}`,
    "",
    "## 1. Navigation definition (`APP_ROUTES`)",
    "",
    "| Key | Href | Label | In sidebar | Roles | Permission | Primary task |",
    "|---|---|---|---|---|---|---|",
  );
  for (const r of routes) {
    out.push(
      `| ${r.key} | \`${r.href}\` | ${r.label} | ${r.hideInNav ? "no" : "yes"} | ${tableCell(r.allowedRoles)} | ${tableCell(r.requiredPermission)} | ${tableCell(r.description)} |`,
    );
  }

  out.push(
    "",
    "## 2. Signed-in routes",
    "",
    "Roles come from the matching `APP_ROUTES` entry (first matching entry, as `findRouteMeta`;",
    "route-level guard). Page gates are role helpers (`canView...`), permission strings and feature",
    "flags found in the page component.",
    "",
    "| Route | Page component | Nav entry | Reached from | Route roles | Route permission | Page gates | Flags | Primary task |",
    "|---|---|---|---|---|---|---|---|---|",
  );
  for (const p of appPages) {
    const g = p.gates;
    const gateList = [
      ...g.helpers,
      ...g.permissions,
      ...(g.forbiddenState ? ["ForbiddenState"] : []),
      ...(g.redirects ? ["redirects"] : []),
    ];
    const task =
      landing.get(p.url)?.title ??
      (p.meta && p.meta.href === p.url ? p.meta.description : null) ??
      (p.comp ? humanize(p.comp.name) : "-");
    out.push(
      `| \`${p.url}\` | ${p.comp?.name ?? "-"} | ${p.meta ? `${p.meta.key}${p.meta.hideInNav ? " (hidden)" : ""}` : "none"} | ${reachedFrom(p.url, p.meta, landing)} | ${tableCell(p.meta?.allowedRoles)} | ${tableCell(p.meta?.requiredPermission)} | ${tableCell(gateList)} | ${tableCell(g.flags)} | ${tableCell(task)} |`,
    );
  }

  out.push(
    "",
    "## 3. Admin landing page",
    "",
    "| Section | Card | Route | Route exists |",
    "|---|---|---|---|",
  );
  const known = new Set(appPages.map((p) => p.url));
  for (const c of landingCards) {
    out.push(
      `| ${sectionTitles[c.section] ?? c.section} | ${cardTitles[c.cardKey] ?? c.cardKey} | \`${c.href}\` | ${known.has(c.href) ? "yes" : "NO"} |`,
    );
  }
  const linked = new Set(landingCards.map((c) => c.href));
  const unlisted = appPages
    .filter((p) => p.url.startsWith("/admin/") && !linked.has(p.url))
    .map((p) => `\`${p.url}\``);
  out.push(
    "",
    `Admin routes without a landing card: ${unlisted.join(", ") || "none"}.`,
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
