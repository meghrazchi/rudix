import type {
  AppRole,
  AuthenticatedSession,
  SessionState,
} from "@/lib/auth-session";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";

export type AppRouteKey =
  | "dashboard"
  | "documents"
  | "collections"
  | "graph"
  | "chat"
  | "agent-workspace"
  | "evaluations"
  | "reports"
  | "pipeline"
  | "connectors"
  | "protect"
  | "settings"
  | "admin"
  | "user-profile";

export type AppRouteMeta = {
  key: AppRouteKey;
  href: string;
  label: string;
  description: string;
  matchPrefixes: string[];
  requiresOrganization: boolean;
  allowedRoles: AppRole[];
  // When set, the user must also hold this permission (on top of the role check).
  requiredPermission?: string;
  hideInNav?: boolean;
  // Not in the menu at all for a user who may not open it.
  hideWhenDenied?: boolean;
};

export type RouteAccessReason =
  | "unauthenticated"
  | "organization_required"
  | "insufficient_role"
  | "insufficient_permission"
  | null;

export type RouteAccess = {
  allowed: boolean;
  reason: RouteAccessReason;
};

export type AppNavigationItem = AppRouteMeta & {
  isActive: boolean;
  hidden: boolean;
  disabled: boolean;
  disabledReason: Exclude<RouteAccessReason, null> | null;
};

// Roles mirror backend ROLE_PERMISSIONS (backend/app/models/permissions.py).
// Reviewer and developer hold every viewer permission (documents, collections,
// graph, chat, agents, evaluations), so they reach the same workspace routes.
// security_admin and billing_admin hold no workspace permission and only reach
// their own profile; owner/admin-only routes stay owner/admin-only.
const WORKSPACE_ROLES: AppRole[] = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
];
const ALL_ROLES: AppRole[] = [
  ...WORKSPACE_ROLES,
  "security_admin",
  "billing_admin",
];

export const APP_ROUTES: AppRouteMeta[] = [
  {
    key: "dashboard",
    href: "/dashboard",
    label: "Dashboard",
    description: "Overview and system performance",
    matchPrefixes: ["/dashboard"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
  },
  {
    key: "documents",
    href: "/documents",
    label: "Documents",
    description: "Manage and monitor uploaded documents",
    matchPrefixes: ["/documents"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    requiredPermission: "documents:view",
  },
  {
    key: "collections",
    href: "/collections",
    label: "Collections",
    description: "Organize documents into knowledge bases by topic or team",
    matchPrefixes: ["/collections"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    requiredPermission: "collections:view",
  },
  {
    key: "graph",
    href: "/graph",
    label: "Graph Explorer",
    description:
      "Search entities, relationships, and evidence-backed provenance",
    matchPrefixes: ["/graph"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    requiredPermission: "graph:view",
  },
  {
    key: "chat",
    href: "/chat",
    label: "Chat",
    description: "Ask questions against indexed documents",
    matchPrefixes: ["/chat"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    requiredPermission: "chat:use",
  },
  {
    key: "agent-workspace",
    href: "/workspace/agent",
    label: "Agent Workspace",
    description: "Run agentic tasks, inspect plans, tool calls, and answers",
    matchPrefixes: ["/workspace/agent"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    requiredPermission: "agents:use",
  },
  {
    key: "evaluations",
    href: "/evaluations",
    label: "Evaluations",
    description: "Track and compare evaluation runs",
    matchPrefixes: ["/evaluations"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    requiredPermission: "evaluations:view",
  },
  {
    key: "reports",
    href: "/reports",
    label: "Reports",
    description: "Understand quality, health, adoption, and access trends",
    matchPrefixes: ["/reports"],
    requiresOrganization: true,
    allowedRoles: ["owner", "admin", "member", "viewer", "reviewer"],
  },
  {
    key: "pipeline",
    href: "/rag-pipeline",
    label: "Pipeline Explorer",
    description: "Inspect processing and query pipeline internals",
    matchPrefixes: ["/rag-pipeline", "/pipeline-explorer"],
    requiresOrganization: true,
    allowedRoles: WORKSPACE_ROLES,
    hideInNav: true,
  },
  {
    key: "connectors",
    href: "/connectors",
    label: "Connectors",
    description: "Connect external sources like Confluence and Google Drive",
    matchPrefixes: ["/connectors"],
    requiresOrganization: true,
    allowedRoles: ["owner", "admin"],
  },
  {
    key: "protect",
    href: "/protect",
    label: "Protect",
    description: "AI security issues, policies, and sensitive content",
    matchPrefixes: ["/protect"],
    requiresOrganization: true,
    // The permission decides, so that custom roles can be given access.
    allowedRoles: ALL_ROLES,
    requiredPermission: "ai_security:view",
    hideWhenDenied: true,
  },
  {
    key: "user-profile",
    href: "/user/profile",
    label: "User Profile",
    description: "Account identity, avatar, preferences, and account actions",
    matchPrefixes: ["/user"],
    requiresOrganization: false,
    allowedRoles: ALL_ROLES,
    hideInNav: true,
  },
  {
    key: "settings",
    href: "/settings",
    label: "Settings",
    description: "Organization and account settings",
    matchPrefixes: ["/settings"],
    requiresOrganization: true,
    allowedRoles: ["owner", "admin"],
    hideInNav: true,
  },
  {
    key: "admin",
    href: "/admin",
    label: "Admin",
    description: "Administrative analytics and controls",
    matchPrefixes: ["/admin"],
    requiresOrganization: true,
    allowedRoles: ["owner", "admin"],
    hideInNav: true,
  },
];

function normalizePathname(pathname: string): string {
  if (!pathname) {
    return "/";
  }
  const withoutQuery = pathname.split("?")[0];
  return withoutQuery.replace(/\/+$/, "") || "/";
}

function hasOrganizationContext(session: AuthenticatedSession): boolean {
  if (session.organizationId?.trim()) {
    return true;
  }

  const provider = getFrontendRuntimeConfig().authProvider;
  if (provider === "app" && session.accessToken?.trim()) {
    // App auth can resolve the active organization server-side from token principal memberships.
    return true;
  }

  return false;
}

export function findRouteMeta(pathname: string): AppRouteMeta | null {
  const normalizedPathname = normalizePathname(pathname);
  return (
    APP_ROUTES.find((route) =>
      route.matchPrefixes.some(
        (prefix) =>
          normalizedPathname === prefix ||
          normalizedPathname.startsWith(`${prefix}/`),
      ),
    ) ?? null
  );
}

export function evaluateRouteAccess(
  route: AppRouteMeta,
  session: AuthenticatedSession | null,
  effectivePermissions?: ReadonlySet<string> | null,
): RouteAccess {
  if (!session) {
    return { allowed: false, reason: "unauthenticated" };
  }
  if (route.requiresOrganization && !hasOrganizationContext(session)) {
    return { allowed: false, reason: "organization_required" };
  }
  if (!route.allowedRoles.includes(session.role)) {
    return { allowed: false, reason: "insufficient_role" };
  }
  if (route.requiredPermission && effectivePermissions !== undefined) {
    const perms = effectivePermissions ?? new Set<string>();
    if (!perms.has(route.requiredPermission)) {
      return { allowed: false, reason: "insufficient_permission" };
    }
  }
  return { allowed: true, reason: null };
}

export function buildNavigationItems(
  pathname: string,
  session: AuthenticatedSession | null,
  effectivePermissions?: ReadonlySet<string> | null,
): AppNavigationItem[] {
  const normalizedPathname = normalizePathname(pathname);

  return APP_ROUTES.map((route) => {
    const access = evaluateRouteAccess(route, session, effectivePermissions);
    const isMissingOrganization = access.reason === "organization_required";
    return {
      ...route,
      isActive: route.matchPrefixes.some(
        (prefix) =>
          normalizedPathname === prefix ||
          normalizedPathname.startsWith(`${prefix}/`),
      ),
      hidden:
        isMissingOrganization ||
        (route.hideInNav ?? false) ||
        (!access.allowed && (route.hideWhenDenied ?? false)),
      disabled: !access.allowed && !isMissingOrganization,
      disabledReason:
        access.allowed || isMissingOrganization ? null : access.reason,
    };
  });
}

export function resolveProtectedRouteRedirect(
  pathname: string,
  state: SessionState,
): string | null {
  const route = findRouteMeta(pathname);
  if (!route) {
    return null;
  }

  if (state.status === "loading") {
    return null;
  }

  const access = evaluateRouteAccess(route, state.session);
  if (access.allowed) {
    return null;
  }

  if (access.reason === "unauthenticated") {
    const encodedPath = encodeURIComponent(normalizePathname(pathname));
    return `/login?next=${encodedPath}`;
  }
  if (access.reason === "organization_required") {
    return "/organization-onboarding";
  }
  return "/forbidden";
}

export function resolveAuthenticatedNavigationTarget(
  pathname: string,
  session: AuthenticatedSession,
): string {
  const normalizedPath = normalizePathname(pathname);
  const route = findRouteMeta(normalizedPath);
  if (!route) {
    return normalizedPath;
  }

  const access = evaluateRouteAccess(route, session);
  if (access.allowed) {
    return normalizedPath;
  }

  if (access.reason === "organization_required") {
    return "/organization-onboarding";
  }

  if (
    access.reason === "insufficient_role" ||
    access.reason === "insufficient_permission"
  ) {
    return "/forbidden";
  }

  const encodedPath = encodeURIComponent(normalizedPath);
  return `/login?next=${encodedPath}`;
}
