"use client";

import { z } from "zod";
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

export const inviteSchema = z.object({
  email: z.string().trim().min(1).email(),
  name: z.string().trim().max(255).optional(),
  role: z.enum(INVITE_ROLES),
});
export type InviteValues = z.infer<typeof inviteSchema>;

export type ConfirmAction =
  | { kind: "remove"; member: TeamMember }
  | { kind: "deactivate"; member: TeamMember }
  | { kind: "revoke"; invitation: OrganizationInvitation };
