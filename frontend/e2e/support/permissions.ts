import { ROLE_PERMISSIONS } from "../../src/lib/role-permissions";

/**
 * What GET /auth/effective-permissions answers for an administrator. The route
 * guard believes this list, so an empty one closes every page.
 */
export const ADMIN_PERMISSIONS = [...ROLE_PERMISSIONS.admin];

/** The same answer for an owner, who also holds the owner-only permissions. */
export const OWNER_PERMISSIONS = [...ROLE_PERMISSIONS.owner];
