import type { FeatureFlagName } from "@/lib/api/feature-flags";
import type { AppRole } from "@/lib/auth-session";
import type { NavIconName } from "@/lib/navigation/icon-names";

/**
 * The one navigation definition (ADR 0001, decision 6). It feeds the user
 * sidebar, the admin sidebar, section tabs, the command palette, breadcrumbs
 * and the route guard, so a page is described once.
 *
 * Labels, one-line purposes and synonyms are messages: `nav.items.<key>`.
 * Access here only decides what is shown and which routes open; the backend
 * stays the authority for every request.
 */
export type NavArea = "user" | "admin";

export type NavGroup =
  // User area: entries with more than one page show them as section tabs.
  | "chat"
  | "connectors"
  | "library"
  | "savedAnswers"
  | "automations"
  | "agentTasks"
  | "insights"
  | "quality"
  // Admin console, in sidebar order.
  | "overview"
  | "people"
  | "sources"
  | "ai"
  | "adminInsights"
  | "security"
  | "developers"
  | "organization"
  | "system"
  // Reachable, but not listed in a sidebar.
  | "account";

export type NavAccess = {
  /** Roles that may open the page. Left out: the permission alone decides. */
  roles?: readonly AppRole[];
  /** Must be held as well (custom roles are resolved by the backend). */
  permission?: string;
  /** Open when any page of the admin console is (admin overview only). */
  anyAdminPage?: true;
};

type NavItemShape = {
  key: string;
  area: NavArea;
  group: NavGroup;
  href: string;
  /** Extra paths that belong to this page; `href` itself always matches. */
  match?: readonly string[];
  /** Match only `href`, not the paths below it. */
  exact?: true;
  icon: NavIconName;
  access: NavAccess;
  /** Roles that see the entry; others may still open a link to it. */
  shownTo?: readonly AppRole[];
  /** Hidden from navigation while the organization has this flag off. */
  flag?: FeatureFlagName | "evaluation_schedules" | "automations";
  /** Listed only once the flag is known to be on: a feature that starts off. */
  optIn?: true;
  /** Never listed (redirect pages, fallback guard). */
  hidden?: true;
  /** Opens without an organization. */
  withoutOrganization?: true;
};

const ADMINS = ["owner", "admin"] as const satisfies readonly AppRole[];

// Roles mirror backend ROLE_PERMISSIONS (backend/app/models/permissions.py).
// security_admin and billing_admin hold no workspace permission.
const WORKSPACE = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
] as const satisfies readonly AppRole[];

const EVERYONE = [
  ...WORKSPACE,
  "security_admin",
  "billing_admin",
] as const satisfies readonly AppRole[];

const QUALITY = [
  "owner",
  "admin",
  "reviewer",
  "developer",
] as const satisfies readonly AppRole[];

export const NAV_ITEMS = [
  // ── User area ───────────────────────────────────────────────────────────
  {
    key: "chat",
    area: "user",
    group: "chat",
    href: "/chat",
    icon: "chat",
    access: { roles: WORKSPACE, permission: "chat:use" },
  },
  {
    // Connected sources, read only. `/connectors/new/*` and `/connectors/<id>`
    // are management pages and belong to the admin entry below.
    key: "connectors",
    area: "user",
    group: "connectors",
    href: "/connectors",
    exact: true,
    icon: "connectors",
    access: { roles: WORKSPACE, permission: "documents:view" },
  },
  {
    key: "documents",
    area: "user",
    group: "library",
    href: "/documents",
    icon: "library",
    access: { roles: WORKSPACE, permission: "documents:view" },
  },
  {
    key: "collections",
    area: "user",
    group: "library",
    href: "/collections",
    icon: "library",
    access: { roles: WORKSPACE, permission: "collections:view" },
  },
  {
    key: "graph",
    area: "user",
    group: "library",
    href: "/graph",
    icon: "library",
    access: { roles: WORKSPACE, permission: "graph:view" },
    flag: "graph_explorer",
  },
  {
    key: "savedAnswers",
    area: "user",
    group: "savedAnswers",
    href: "/knowledge",
    icon: "savedAnswers",
    access: { roles: WORKSPACE },
  },
  {
    // Who may use chat may have automations (OWNER_ROLES of the backend).
    key: "automations",
    area: "user",
    group: "automations",
    href: "/automations",
    icon: "automations",
    access: {
      roles: ["owner", "admin", "member", "viewer"],
      permission: "chat:use",
    },
    flag: "automations",
    optIn: true,
  },
  {
    key: "agentTasks",
    area: "user",
    group: "agentTasks",
    href: "/workspace/agent",
    icon: "agentTasks",
    access: { roles: WORKSPACE, permission: "agents:use" },
    flag: "agents",
  },
  {
    key: "insights",
    area: "user",
    group: "insights",
    href: "/insights",
    icon: "insights",
    access: { roles: WORKSPACE },
  },
  {
    key: "reports",
    area: "user",
    group: "insights",
    href: "/reports",
    icon: "insights",
    access: { roles: ["owner", "admin", "member", "viewer", "reviewer"] },
  },
  {
    key: "evaluations",
    area: "user",
    group: "quality",
    href: "/evaluations",
    icon: "quality",
    access: { roles: WORKSPACE, permission: "evaluations:view" },
    shownTo: QUALITY,
  },
  {
    key: "evaluationRuns",
    area: "user",
    group: "quality",
    href: "/evaluations/runs",
    match: ["/evaluations/calibration"],
    icon: "quality",
    access: { roles: WORKSPACE, permission: "evaluations:view" },
    shownTo: QUALITY,
  },
  {
    // The page still opens while the flag is off: schedules made before can
    // be paused or deleted there.
    key: "evaluationSchedules",
    area: "user",
    group: "quality",
    href: "/evaluations/schedules",
    icon: "quality",
    access: { roles: WORKSPACE, permission: "evaluations:view" },
    shownTo: QUALITY,
    flag: "evaluation_schedules",
  },
  {
    key: "abTests",
    area: "user",
    group: "quality",
    href: "/evaluations/ab-tests",
    icon: "quality",
    access: { roles: WORKSPACE, permission: "evaluations:view" },
    shownTo: QUALITY,
  },
  {
    key: "pipeline",
    area: "user",
    group: "quality",
    href: "/rag-pipeline",
    icon: "quality",
    access: { roles: WORKSPACE },
    shownTo: QUALITY,
  },
  {
    key: "profile",
    area: "user",
    group: "account",
    href: "/user/profile",
    match: ["/user"],
    icon: "profile",
    access: { roles: EVERYONE },
    withoutOrganization: true,
  },
  {
    // Kept for one release: sends each tab to its new page.
    key: "settings",
    area: "user",
    group: "account",
    href: "/settings",
    icon: "profile",
    access: { roles: EVERYONE },
    hidden: true,
  },

  // ── Admin console ───────────────────────────────────────────────────────
  {
    key: "adminOverview",
    area: "admin",
    group: "overview",
    href: "/admin",
    exact: true,
    icon: "overview",
    access: { anyAdminPage: true },
  },
  {
    // Any `/admin/*` path without its own entry stays owner and admin only.
    key: "adminFallback",
    area: "admin",
    group: "account",
    href: "/admin",
    icon: "overview",
    access: { roles: ADMINS },
    hidden: true,
  },
  {
    key: "members",
    area: "admin",
    group: "people",
    href: "/admin/people/members",
    icon: "people",
    access: { roles: [...ADMINS, "security_admin"], permission: "team:view" },
  },
  {
    key: "roles",
    area: "admin",
    group: "people",
    href: "/admin/people/roles",
    icon: "people",
    access: { roles: ADMINS, permission: "roles:view" },
  },
  {
    key: "accessChecker",
    area: "admin",
    group: "people",
    href: "/admin/people/access",
    icon: "people",
    access: { permission: "security_center:view" },
  },
  {
    key: "sso",
    area: "admin",
    group: "people",
    href: "/admin/people/sso",
    icon: "people",
    access: { roles: ADMINS },
  },
  {
    key: "manageConnectors",
    area: "admin",
    group: "sources",
    href: "/admin/sources/connectors",
    match: ["/connectors"],
    icon: "connectors",
    access: { roles: ADMINS },
  },
  {
    key: "processing",
    area: "admin",
    group: "sources",
    href: "/admin/sources/processing",
    icon: "sources",
    access: { roles: ADMINS },
  },
  {
    key: "metadata",
    area: "admin",
    group: "sources",
    href: "/admin/sources/metadata",
    icon: "sources",
    access: { roles: ADMINS },
  },
  {
    key: "sourceHealth",
    area: "admin",
    group: "sources",
    href: "/admin/sources/health",
    icon: "sources",
    access: { roles: ADMINS },
  },
  {
    key: "verifiedAnswers",
    area: "admin",
    group: "sources",
    href: "/admin/sources/verified-answers",
    icon: "sources",
    access: { roles: ADMINS },
  },
  {
    key: "memory",
    area: "admin",
    group: "sources",
    href: "/admin/sources/memory",
    icon: "sources",
    access: { roles: ADMINS },
  },
  {
    key: "models",
    area: "admin",
    group: "ai",
    href: "/admin/ai/models",
    icon: "ai",
    access: { roles: ADMINS },
  },
  {
    key: "answerSettings",
    area: "admin",
    group: "ai",
    href: "/admin/ai/answers",
    icon: "ai",
    access: { roles: ADMINS },
  },
  {
    key: "agentSettings",
    area: "admin",
    group: "ai",
    href: "/admin/ai/agents",
    icon: "ai",
    access: { roles: ADMINS },
  },
  {
    key: "automationSettings",
    area: "admin",
    group: "ai",
    href: "/admin/ai/automations",
    icon: "ai",
    access: { roles: ADMINS },
    flag: "automations",
    optIn: true,
  },
  {
    key: "bots",
    area: "admin",
    group: "ai",
    href: "/admin/ai/bots",
    icon: "ai",
    access: { roles: ADMINS },
  },
  {
    key: "usage",
    area: "admin",
    group: "adminInsights",
    href: "/admin/insights/usage",
    icon: "insights",
    access: { roles: ADMINS },
  },
  {
    key: "adoption",
    area: "admin",
    group: "adminInsights",
    href: "/admin/insights/adoption",
    icon: "insights",
    access: { roles: ADMINS },
  },
  {
    key: "answerQuality",
    area: "admin",
    group: "adminInsights",
    href: "/admin/insights/quality",
    icon: "insights",
    access: { roles: ADMINS },
  },
  {
    // The backend gates this by role; there is no feedback permission.
    key: "feedbackReview",
    area: "admin",
    group: "adminInsights",
    href: "/admin/insights/feedback",
    icon: "insights",
    access: { roles: [...ADMINS, "reviewer"] },
  },
  {
    key: "safetyTests",
    area: "admin",
    group: "adminInsights",
    href: "/admin/insights/safety",
    icon: "insights",
    access: { roles: ADMINS },
  },
  {
    key: "graphHealth",
    area: "admin",
    group: "adminInsights",
    href: "/admin/insights/graph",
    icon: "insights",
    access: { roles: ADMINS },
    flag: "graph_explorer",
  },
  {
    key: "securityOverview",
    area: "admin",
    group: "security",
    href: "/admin/security",
    exact: true,
    icon: "security",
    access: { roles: ADMINS },
  },
  {
    // The permission alone decides, so that custom roles can be given access.
    key: "protect",
    area: "admin",
    group: "security",
    href: "/protect",
    icon: "security",
    access: { permission: "ai_security:view" },
  },
  {
    key: "securityPolicy",
    area: "admin",
    group: "security",
    href: "/admin/security/policy",
    icon: "security",
    access: { roles: ADMINS },
  },
  {
    key: "auditLog",
    area: "admin",
    group: "security",
    href: "/admin/security/audit-log",
    icon: "security",
    access: { roles: ADMINS },
  },
  {
    key: "dataExport",
    area: "admin",
    group: "security",
    href: "/admin/security/data",
    icon: "security",
    access: { roles: ADMINS },
  },
  {
    key: "apiKeys",
    area: "admin",
    group: "developers",
    href: "/admin/developers/api-keys",
    icon: "developers",
    access: { permission: "api_keys:list" },
  },
  {
    key: "serviceAccounts",
    area: "admin",
    group: "developers",
    href: "/admin/developers/service-accounts",
    icon: "developers",
    access: { permission: "service_accounts:list" },
  },
  {
    key: "webhooks",
    area: "admin",
    group: "developers",
    href: "/admin/developers/webhooks",
    icon: "developers",
    access: { permission: "webhooks:list" },
  },
  {
    key: "organizationProfile",
    area: "admin",
    group: "organization",
    href: "/admin/organization",
    exact: true,
    icon: "organization",
    access: { roles: ADMINS },
  },
  {
    key: "workspaceDefaults",
    area: "admin",
    group: "organization",
    href: "/admin/organization/defaults",
    icon: "organization",
    access: { roles: ADMINS },
  },
  {
    key: "billing",
    area: "admin",
    group: "organization",
    href: "/admin/organization/billing",
    icon: "organization",
    access: { permission: "billing:view" },
  },
  {
    key: "limits",
    area: "admin",
    group: "organization",
    href: "/admin/organization/limits",
    icon: "organization",
    access: { roles: ADMINS },
  },
  {
    key: "email",
    area: "admin",
    group: "organization",
    href: "/admin/organization/email",
    icon: "organization",
    access: { roles: ADMINS },
  },
  {
    key: "features",
    area: "admin",
    group: "organization",
    href: "/admin/organization/features",
    icon: "organization",
    access: { roles: ADMINS },
  },
  {
    key: "health",
    area: "admin",
    group: "system",
    href: "/admin/system/health",
    icon: "system",
    access: { roles: ADMINS },
  },
  {
    key: "incidents",
    area: "admin",
    group: "system",
    href: "/admin/system/incidents",
    icon: "system",
    access: { roles: ADMINS },
  },
  {
    key: "searchIndex",
    area: "admin",
    group: "system",
    href: "/admin/system/search-index",
    icon: "system",
    access: { roles: ADMINS },
  },
  {
    key: "troubleshooting",
    area: "admin",
    group: "system",
    href: "/admin/system/troubleshooting",
    icon: "system",
    access: { roles: ADMINS, permission: "security_center:view" },
  },
] as const satisfies readonly NavItemShape[];

export type NavItemKey = (typeof NAV_ITEMS)[number]["key"];
export type NavItem = Omit<NavItemShape, "key"> & { key: NavItemKey };

/** Same list with the wide item type, for code that loops over it. */
export const NAVIGATION: readonly NavItem[] = NAV_ITEMS;

export function navItem(key: NavItemKey): NavItem {
  return NAVIGATION.find((item) => item.key === key) as NavItem;
}

export function normalizePathname(pathname: string): string {
  return pathname.split(/[?#]/)[0].replace(/\/+$/, "") || "/";
}

function matchLength(item: NavItem, path: string): number {
  if (path === item.href) return item.href.length + (item.exact ? 1 : 0);
  const prefixes = item.exact ? [] : [item.href, ...(item.match ?? [])];
  return Math.max(
    0,
    ...prefixes
      .filter((prefix) => path === prefix || path.startsWith(`${prefix}/`))
      .map((prefix) => prefix.length),
  );
}

/** The page a path belongs to: the most specific entry wins. */
export function findNavItem(pathname: string): NavItem | null {
  const path = normalizePathname(pathname);
  let best: NavItem | null = null;
  let bestLength = 0;
  for (const item of NAVIGATION) {
    const length = matchLength(item, path);
    if (length > bestLength) {
      best = item;
      bestLength = length;
    }
  }
  return best;
}

/** Sidebar order of the user area. */
export const USER_GROUPS = [
  "chat",
  "connectors",
  "library",
  "savedAnswers",
  "automations",
  "agentTasks",
  "insights",
  "quality",
] as const satisfies readonly NavGroup[];

/** Sidebar order of the admin console, after the overview. */
export const ADMIN_GROUPS = [
  "people",
  "sources",
  "ai",
  "adminInsights",
  "security",
  "developers",
  "organization",
  "system",
] as const satisfies readonly NavGroup[];
