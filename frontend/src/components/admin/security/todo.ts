import type { AuditLogListItemResponse } from "@/lib/api/admin-usage";
import type { getOrganizationSettings } from "@/lib/api/organization";
import type { LoginPolicy, SecurityPosture } from "@/lib/api/security";

export type Todo = {
  id: string;
  urgent: boolean;
  /** Page where it can be changed; the deployment controls the rest. */
  href?: string;
};

const POLICY = "/admin/security/policy";
const DEFAULTS = "/admin/organization/defaults";
const AUDIT_LOG = "/admin/security/audit-log";
/** A session of more than a week counts as open-ended. */
const LONG_SESSION_HOURS = 168;

/** Kinds of events a working audit log normally contains. */
const AUDIT_KINDS: Record<string, (action: string) => boolean> = {
  "auth-login-logout": (action) =>
    action.startsWith("auth.login.") || action.startsWith("auth.logout."),
  "token-refresh-failure": (action) => action === "auth.refresh.failed",
  "upload-delete": (action) =>
    action.startsWith("document.upload.") ||
    action.startsWith("document.delete."),
  "policy-changes": (action) => action.includes("policy"),
  "chat-export-share": (action) =>
    action.startsWith("chat.") ||
    action.includes("export") ||
    action.includes("share"),
  "api-key-webhook": (action) =>
    action.includes("api_key") || action.includes("webhook"),
  "admin-changes": (action) => action.startsWith("admin."),
};

/** Kinds without an event in the list. */
export function missingAuditKinds(
  items: readonly AuditLogListItemResponse[],
): string[] {
  return Object.keys(AUDIT_KINDS).filter(
    (kind) =>
      !items.some((item) => AUDIT_KINDS[kind](item.action.toLowerCase())),
  );
}

/** Failed and severe events in the list. */
export function auditProblems(items: readonly AuditLogListItemResponse[]) {
  return {
    failed: items.filter((item) => item.result === "failure").length,
    severe: items.filter((item) =>
      ["high", "critical"].includes(
        String(item.severity ?? "")
          .trim()
          .toLowerCase(),
      ),
    ).length,
  };
}

/** What an admin should change, urgent items first. Unknown is not a problem. */
export function securityTodos(signals: {
  policy: LoginPolicy | undefined;
  posture: SecurityPosture | undefined;
  organization: Awaited<ReturnType<typeof getOrganizationSettings>> | undefined;
  audit: readonly AuditLogListItemResponse[] | undefined;
}): Todo[] {
  const { policy, posture, organization, audit } = signals;
  const list: (Todo | false | undefined)[] = [
    policy && !policy.mfa_required
      ? { id: "mfa-disabled", urgent: true, href: POLICY }
      : undefined,
    organization && organization.retention_days == null
      ? { id: "retention-unbounded", urgent: true, href: DEFAULTS }
      : undefined,
    posture?.tenant_isolation === false && {
      id: "tenant-isolation-inactive",
      urgent: true,
    },
    posture?.prompt_injection_protection === false && {
      id: "prompt-injection-disabled",
      urgent: true,
    },
    posture?.citation_validation === false && {
      id: "citation-validation-disabled",
      urgent: true,
    },
    posture?.output_validation === false && {
      id: "output-validation-disabled",
      urgent: false,
    },
    policy && !policy.sso_required
      ? { id: "sso-optional", urgent: false, href: POLICY }
      : undefined,
    policy?.domain_allowlist.length === 0 && {
      id: "domain-allowlist-empty",
      urgent: false,
      href: POLICY,
    },
    policy && (policy.session_timeout_hours ?? Infinity) > LONG_SESSION_HOURS
      ? { id: "session-timeout-weak", urgent: false, href: POLICY }
      : undefined,
    organization?.source_download === "all" && {
      id: "source-download-open",
      urgent: false,
      href: DEFAULTS,
    },
    audit?.length === 0
      ? { id: "audit-events-empty", urgent: false, href: AUDIT_LOG }
      : audit && missingAuditKinds(audit).length > 0
        ? { id: "audit-control-gaps", urgent: false, href: AUDIT_LOG }
        : undefined,
  ];
  return list.filter((todo): todo is Todo => Boolean(todo));
}
