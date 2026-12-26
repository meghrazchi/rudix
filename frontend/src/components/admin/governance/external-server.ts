import type { ExternalMcpServerPolicy } from "@/lib/api/admin-governance";

/** An outside tool server while it is edited. */
export type ServerDraft = {
  id: string;
  url: string;
  auth: ExternalMcpServerPolicy["auth_type"];
  header: string;
  secret: string;
  allow: string;
  readOnly: string;
  changing: string;
  roles: string[];
  enabled: boolean;
  expose: boolean;
  approval: boolean;
};

export type ServerProblem =
  | "id"
  | "taken"
  | "url"
  | "header"
  | "secret"
  | "both";

const ID = /^[a-z0-9][a-z0-9._-]{1,63}$/;
const list = (text: string) => [
  ...new Set(
    text
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
  ),
];

export function toDraft(server: ExternalMcpServerPolicy | null): ServerDraft {
  return {
    id: server?.server_id ?? "",
    url: server?.base_url ?? "",
    auth: server?.auth_type ?? "none",
    header: server?.auth_header_name ?? "",
    secret: server?.auth_secret_ref ?? "",
    allow: server?.allow_tools.join(", ") ?? "",
    readOnly: server?.read_only_tools.join(", ") ?? "",
    changing: server?.side_effect_tools.join(", ") ?? "",
    roles: server?.required_roles ?? ["owner", "admin"],
    enabled: server?.enabled ?? true,
    expose: server?.expose_on_mcp_surface ?? false,
    approval: server?.approval_required_for_side_effect ?? true,
  };
}

export function toServer(draft: ServerDraft): ExternalMcpServerPolicy {
  return {
    server_id: draft.id.trim(),
    enabled: draft.enabled,
    transport: "streamable_http",
    base_url: draft.url.trim(),
    auth_type: draft.auth,
    auth_header_name:
      draft.auth === "header" ? draft.header.trim() || null : null,
    auth_secret_ref: draft.auth === "none" ? null : draft.secret.trim() || null,
    allow_tools: list(draft.allow),
    read_only_tools: list(draft.readOnly),
    side_effect_tools: list(draft.changing),
    required_roles: draft.roles,
    expose_on_mcp_surface: draft.expose,
    approval_required_for_side_effect: draft.approval,
  };
}

/** The same checks as the server, so a mistake is said next to its field. */
export function problemsOf(
  draft: ServerDraft,
  taken: readonly string[],
): ServerProblem[] {
  const server = toServer(draft);
  const problems: ServerProblem[] = [];
  if (!ID.test(server.server_id)) problems.push("id");
  if (taken.includes(server.server_id)) problems.push("taken");
  if (!/^https?:\/\/[^\s/]+/.test(server.base_url)) problems.push("url");
  if (server.auth_type === "header" && !server.auth_header_name) {
    problems.push("header");
  }
  if (server.auth_type !== "none" && !server.auth_secret_ref) {
    problems.push("secret");
  }
  if (
    server.read_only_tools.some((name) =>
      server.side_effect_tools.includes(name),
    )
  ) {
    problems.push("both");
  }
  return problems;
}
