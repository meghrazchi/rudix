"use client";

import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { type TeamMember } from "@/lib/api/team";
import { type OrganizationInvitation } from "@/lib/api/team-invitations";

export const PAGE_SIZE = 20;

/** Roles an admin can give; the owner role moves by a transfer only. */
export const INVITE_ROLES = [
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
  "security_admin",
  "billing_admin",
] as const;

/** Message key of a role in `adminTeam.roles`. */
export function roleKey(role: string): string {
  if (role === "security_admin") return "roles.securityAdmin";
  if (role === "billing_admin") return "roles.billingAdmin";
  return `roles.${role}`;
}

const ERROR_KEYS: Record<string, string> = {
  already_member: "errors.alreadyMember",
  member_not_manageable: "errors.memberNotManageable",
  role_not_grantable: "errors.roleNotGrantable",
};

/** Text of a failed team action, translated where the server names the rule. */
export function teamErrorText(
  t: (key: string) => string,
  error: unknown,
): string {
  const key = isApiClientError(error) ? ERROR_KEYS[error.code] : undefined;
  return key ? t(key) : getApiErrorMessage(error);
}

export type ConfirmAction =
  | { kind: "remove"; member: TeamMember }
  | { kind: "deactivate"; member: TeamMember }
  | { kind: "reactivate"; member: TeamMember }
  | { kind: "revoke"; invitation: OrganizationInvitation };
