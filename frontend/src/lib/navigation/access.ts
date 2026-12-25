import type { AuthenticatedSession, SessionState } from "@/lib/auth-session";
import {
  ADMIN_GROUPS,
  NAVIGATION,
  USER_GROUPS,
  navItem,
  type NavGroup,
  type NavItem,
} from "@/lib/navigation/definition";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";
import { ROLE_PERMISSIONS } from "@/lib/role-permissions";

export type RouteAccessReason =
  | "unauthenticated"
  | "organization_required"
  | "insufficient_role"
  | "insufficient_permission";

/** Null means the page opens. */
export type RouteDenial = RouteAccessReason | null;

export const HOME_HREF = "/chat";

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

function hasOrganization(session: AuthenticatedSession): boolean {
  if (session.organizationId?.trim()) return true;
  // App auth resolves the organization on the server from the token.
  return (
    getFrontendRuntimeConfig().authProvider === "app" &&
    Boolean(session.accessToken?.trim())
  );
}

/**
 * Why a page does not open, or null. `permissions` are the effective ones from
 * the backend; the role's built-in set stands in while they load.
 */
export function denyReason(
  item: NavItem,
  session: AuthenticatedSession | null,
  permissions?: ReadonlySet<string> | null,
): RouteDenial {
  if (!session) return "unauthenticated";
  if (!item.withoutOrganization && !hasOrganization(session)) {
    return "organization_required";
  }
  const { roles, permission, anyAdminPage } = item.access;
  if (anyAdminPage) {
    return NAVIGATION.some(
      (page) =>
        page.area === "admin" &&
        !page.access.anyAdminPage &&
        denyReason(page, session, permissions) === null,
    )
      ? null
      : "insufficient_role";
  }
  if (roles && !roles.includes(session.role)) return "insufficient_role";
  const held = permissions ?? ROLE_PERMISSIONS[session.role];
  if (permission && !held.has(permission)) return "insufficient_permission";
  return null;
}

export type NavVisibility = {
  session: AuthenticatedSession | null;
  permissions?: ReadonlySet<string> | null;
  /** Organization flags; an unknown flag never hides an entry. */
  flags?: Readonly<Record<string, boolean>>;
};

/** Pages to list for this person, in definition order. */
export function visibleNavItems({
  session,
  permissions,
  flags = {},
}: NavVisibility): NavItem[] {
  return NAVIGATION.filter(
    (item) =>
      !item.hidden &&
      !(item.flag && flags[item.flag] === false) &&
      (!item.shownTo ||
        (session !== null && item.shownTo.includes(session.role))) &&
      denyReason(item, session, permissions) === null,
  );
}

export type NavGroupEntry = { group: NavGroup; items: NavItem[] };

/** Visible pages by group, empty groups left out. */
export function groupNavItems(
  items: readonly NavItem[],
  area: "user" | "admin",
): NavGroupEntry[] {
  const order: readonly NavGroup[] =
    area === "user" ? USER_GROUPS : ADMIN_GROUPS;
  return order
    .map((group) => ({
      group,
      items: items.filter((item) => item.area === area && item.group === group),
    }))
    .filter((entry) => entry.items.length > 0);
}

/**
 * First page after sign-in: the person's own choice when it opens, else chat,
 * else the first admin page of a narrow role, else the profile. A stored
 * `/dashboard` is the former default, not a choice, and means chat.
 */
export function landingPath(
  session: AuthenticatedSession,
  preferred?: string | null,
  permissions?: ReadonlySet<string> | null,
): string {
  const chatDenial = denyReason(navItem("chat"), session, permissions);
  if (chatDenial === "organization_required") return "/organization-onboarding";
  const preferredItem = NAVIGATION.find(
    (item) => item.href === preferred && !item.hidden,
  );
  if (
    preferredItem &&
    denyReason(preferredItem, session, permissions) === null
  ) {
    return preferredItem.href;
  }
  if (chatDenial === null) return HOME_HREF;
  const firstAdminPage = visibleNavItems({ session, permissions }).find(
    (item) => item.area === "admin" && !item.access.anyAdminPage,
  );
  return (firstAdminPage ?? navItem("profile")).href;
}

function denialTarget(
  item: NavItem,
  denial: RouteAccessReason,
  pathname: string,
  session: AuthenticatedSession | null,
  permissions?: ReadonlySet<string> | null,
): string {
  if (denial === "unauthenticated" || !session) {
    return `/login?next=${encodeURIComponent(pathname)}`;
  }
  if (denial === "organization_required") return "/organization-onboarding";
  // Chat is home: someone without chat goes to their own first page instead.
  return item.key === "chat"
    ? landingPath(session, null, permissions)
    : "/forbidden";
}

/** Where the guard sends this person instead, or null to show the page. */
export function resolveProtectedRouteRedirect(
  pathname: string,
  state: SessionState,
  permissions?: ReadonlySet<string> | null,
): string | null {
  const item = findNavItem(pathname);
  if (!item || state.status === "loading") return null;
  const denial = denyReason(item, state.session, permissions);
  return denial === null
    ? null
    : denialTarget(
        item,
        denial,
        normalizePathname(pathname),
        state.session,
        permissions,
      );
}

/** Target after sign-in for `next`; keeps its query string. */
export function resolveAuthenticatedNavigationTarget(
  target: string,
  session: AuthenticatedSession,
): string {
  const item = findNavItem(target);
  const denial = item ? denyReason(item, session) : null;
  return item && denial
    ? denialTarget(item, denial, normalizePathname(target), session)
    : target;
}
