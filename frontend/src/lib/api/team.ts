import type { Overlay, Served } from "@/lib/api/schema-helpers";
import type { components } from "@/lib/api/generated/schema";

import { apiRequest } from "@/lib/api/request";
import type { AppRole } from "@/lib/auth-session";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";
import { publicEnv } from "@/lib/public-env";

type Schemas = components["schemas"];

export type TeamMemberRole = AppRole;
export type TeamInviteRole = Exclude<AppRole, "owner">;

export type UpdateTeamMemberRolePayload =
  Schemas["UpdateTeamMemberRoleRequest"];

export type TeamMemberStatus =
  | "active"
  | "invited"
  | "disabled"
  | "suspended"
  | "unknown";

export type TeamMember = Overlay<
  Served<Schemas["TeamMemberResponse"]>,
  { role: TeamMemberRole; status: TeamMemberStatus }
>;

export type TeamMemberListResponse = Overlay<
  Served<Schemas["TeamMemberListResponse"]>,
  { items: TeamMember[] }
>;

export type TeamMemberListParams = {
  limit?: number;
  offset?: number;
  search?: string;
  role?: string;
  status?: string;
};

export type InviteTeamMemberRequest = Schemas["InviteTeamMemberRequest"];

export type InviteTeamMemberResponse = Served<
  Schemas["InviteTeamMemberResponse"]
>;

export type UpdateTeamMemberRoleRequest =
  Schemas["UpdateTeamMemberRoleRequest"];

export type TeamCapabilities = {
  listMembersEnabled: boolean;
  inviteEnabled: boolean;
  updateRoleEnabled: boolean;
  removeMemberEnabled: boolean;
};

export class TeamEndpointUnavailableError extends Error {
  readonly endpointKey: keyof TeamCapabilities;

  constructor(endpointKey: keyof TeamCapabilities) {
    super("Team membership endpoint is not configured");
    this.name = "TeamEndpointUnavailableError";
    this.endpointKey = endpointKey;
  }
}

function trimToNull(value: string | null | undefined): string | null {
  if (!value) {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function resolveTemplateEndpoint(
  template: string | null,
  memberId: string,
): string | null {
  if (!template) {
    return null;
  }
  if (template.includes("{memberId}")) {
    return template.replaceAll("{memberId}", encodeURIComponent(memberId));
  }
  if (template.endsWith("/")) {
    return `${template}${encodeURIComponent(memberId)}`;
  }
  return `${template}/${encodeURIComponent(memberId)}`;
}

const VALID_TEAM_ROLES: ReadonlySet<string> = new Set([
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
  "security_admin",
  "billing_admin",
]);

export function normalizeRole(value: unknown): TeamMemberRole {
  if (typeof value === "string" && VALID_TEAM_ROLES.has(value)) {
    return value as TeamMemberRole;
  }
  return "viewer";
}

export function normalizeStatus(value: unknown): TeamMemberStatus {
  if (
    value === "active" ||
    value === "invited" ||
    value === "disabled" ||
    value === "suspended"
  ) {
    return value;
  }
  return "unknown";
}

function normalizeMember(value: unknown, index: number): TeamMember {
  const raw =
    value && typeof value === "object"
      ? (value as Record<string, unknown>)
      : {};

  const memberId =
    typeof raw.member_id === "string" && raw.member_id.trim().length > 0
      ? raw.member_id.trim()
      : `member-${index + 1}`;

  const email =
    typeof raw.email === "string" && raw.email.trim().length > 0
      ? raw.email.trim()
      : "unknown@example.com";

  return {
    member_id: memberId,
    user_id:
      typeof raw.user_id === "string" && raw.user_id.trim().length > 0
        ? raw.user_id.trim()
        : null,
    name:
      typeof raw.name === "string" && raw.name.trim().length > 0
        ? raw.name.trim()
        : email,
    email,
    role: normalizeRole(raw.role),
    custom_role_id:
      typeof raw.custom_role_id === "string" &&
      raw.custom_role_id.trim().length > 0
        ? raw.custom_role_id.trim()
        : null,
    status: normalizeStatus(raw.status),
    created_at:
      typeof raw.created_at === "string" && raw.created_at.trim().length > 0
        ? raw.created_at.trim()
        : null,
    updated_at:
      typeof raw.updated_at === "string" && raw.updated_at.trim().length > 0
        ? raw.updated_at.trim()
        : null,
  };
}

function normalizeMemberListResponse(payload: unknown): TeamMemberListResponse {
  const raw =
    payload && typeof payload === "object"
      ? (payload as Record<string, unknown>)
      : {};
  const items = Array.isArray(raw.items)
    ? raw.items.map((item, index) => normalizeMember(item, index))
    : [];

  const total =
    typeof raw.total === "number" && Number.isFinite(raw.total)
      ? raw.total
      : items.length;
  const limit =
    typeof raw.limit === "number" && Number.isFinite(raw.limit)
      ? raw.limit
      : items.length;
  const offset =
    typeof raw.offset === "number" && Number.isFinite(raw.offset)
      ? raw.offset
      : 0;

  return {
    items,
    total,
    limit,
    offset,
  };
}

function normalizeInviteResponse(payload: unknown): InviteTeamMemberResponse {
  const raw =
    payload && typeof payload === "object"
      ? (payload as Record<string, unknown>)
      : {};
  const member = normalizeMember(raw.member ?? raw, 0);
  return {
    member,
    invited: raw.invited !== false,
  };
}

function getTeamEndpoints() {
  return {
    listMembersUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL",
        process.env.NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL,
      ),
    ),
    inviteUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_TEAM_MEMBERS_INVITE_URL",
        process.env.NEXT_PUBLIC_TEAM_MEMBERS_INVITE_URL,
      ),
    ),
    updateRoleTemplate: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_TEAM_MEMBER_ROLE_UPDATE_URL_TEMPLATE",
        process.env.NEXT_PUBLIC_TEAM_MEMBER_ROLE_UPDATE_URL_TEMPLATE,
      ),
    ),
    removeMemberTemplate: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_TEAM_MEMBER_REMOVE_URL_TEMPLATE",
        process.env.NEXT_PUBLIC_TEAM_MEMBER_REMOVE_URL_TEMPLATE,
      ),
    ),
    setPasswordTemplate: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_TEAM_MEMBER_SET_PASSWORD_URL_TEMPLATE",
        process.env.NEXT_PUBLIC_TEAM_MEMBER_SET_PASSWORD_URL_TEMPLATE,
      ),
    ),
  };
}

export function getTeamCapabilities(): TeamCapabilities {
  const endpoints = getTeamEndpoints();
  const allowUnavailableEndpoints =
    getFrontendRuntimeConfig().features.unavailableBackendEndpoints;

  if (!allowUnavailableEndpoints) {
    const allConfigured = Boolean(
      endpoints.listMembersUrl &&
      endpoints.inviteUrl &&
      endpoints.updateRoleTemplate &&
      endpoints.removeMemberTemplate,
    );
    return {
      listMembersEnabled: allConfigured,
      inviteEnabled: allConfigured,
      updateRoleEnabled: allConfigured,
      removeMemberEnabled: allConfigured,
    };
  }

  return {
    listMembersEnabled: Boolean(endpoints.listMembersUrl),
    inviteEnabled: Boolean(endpoints.inviteUrl),
    updateRoleEnabled: Boolean(endpoints.updateRoleTemplate),
    removeMemberEnabled: Boolean(endpoints.removeMemberTemplate),
  };
}

export function isTeamEndpointUnavailableError(
  error: unknown,
): error is TeamEndpointUnavailableError {
  return error instanceof TeamEndpointUnavailableError;
}

export async function listTeamMembers(
  params: TeamMemberListParams = {},
): Promise<TeamMemberListResponse> {
  const { listMembersUrl } = getTeamEndpoints();
  if (!listMembersUrl) {
    throw new TeamEndpointUnavailableError("listMembersEnabled");
  }

  const limit =
    typeof params.limit === "number" &&
    Number.isFinite(params.limit) &&
    params.limit > 0
      ? Math.floor(params.limit)
      : undefined;
  const offset =
    typeof params.offset === "number" &&
    Number.isFinite(params.offset) &&
    params.offset >= 0
      ? Math.floor(params.offset)
      : undefined;
  const search =
    typeof params.search === "string" && params.search.trim().length > 0
      ? params.search.trim()
      : undefined;

  const role =
    typeof params.role === "string" && params.role.trim().length > 0
      ? params.role.trim()
      : undefined;
  const member_status =
    typeof params.status === "string" && params.status.trim().length > 0
      ? params.status.trim()
      : undefined;

  const payload = await apiRequest<unknown>(listMembersUrl, {
    method: "GET",
    query: {
      limit,
      offset,
      search,
      role,
      status: member_status,
    },
    retry: false,
  });
  return normalizeMemberListResponse(payload);
}

export async function inviteTeamMember(
  request: InviteTeamMemberRequest,
): Promise<InviteTeamMemberResponse> {
  const { inviteUrl } = getTeamEndpoints();
  if (!inviteUrl) {
    throw new TeamEndpointUnavailableError("inviteEnabled");
  }
  const payload = await apiRequest<unknown>(inviteUrl, {
    method: "POST",
    json: {
      email: request.email,
      role: request.role,
      ...(request.name ? { name: request.name } : {}),
    },
    retry: false,
  });
  return normalizeInviteResponse(payload);
}

export async function updateTeamMemberRole(
  memberId: string,
  request: UpdateTeamMemberRoleRequest,
): Promise<TeamMember> {
  const { updateRoleTemplate } = getTeamEndpoints();
  const url = resolveTemplateEndpoint(updateRoleTemplate, memberId);
  if (!url) {
    throw new TeamEndpointUnavailableError("updateRoleEnabled");
  }
  const payload = await apiRequest<unknown>(url, {
    method: "PATCH",
    json: {
      role: request.role,
    },
    retry: false,
  });
  // An empty (null) body normalizes to a member with defaults, as for invites.
  const raw =
    payload && typeof payload === "object"
      ? (payload as Record<string, unknown>)
      : {};
  return normalizeMember(raw.member ?? raw, 0);
}

export async function removeTeamMember(
  memberId: string,
): Promise<{ removed: boolean }> {
  const { removeMemberTemplate } = getTeamEndpoints();
  const url = resolveTemplateEndpoint(removeMemberTemplate, memberId);
  if (!url) {
    throw new TeamEndpointUnavailableError("removeMemberEnabled");
  }
  await apiRequest<unknown>(url, {
    method: "DELETE",
    retry: false,
  });
  return { removed: true };
}

export async function setMemberPassword(
  memberId: string,
  password: string,
): Promise<void> {
  const { setPasswordTemplate } = getTeamEndpoints();
  const url = resolveTemplateEndpoint(setPasswordTemplate, memberId);
  if (!url) {
    throw new Error("Set password endpoint not configured");
  }
  await apiRequest<unknown>(url, {
    method: "POST",
    json: { password },
    retry: false,
  });
}
