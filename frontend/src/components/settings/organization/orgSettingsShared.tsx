import { z } from "zod";

import type { AppRole } from "@/lib/auth-session";
import type {
  IngestionDefaults,
  OrganizationProfile,
  OrganizationSettings,
} from "@/lib/api/organization";

// ── Form values ───────────────────────────────────────────────────────────────

export const slugPattern = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?$|^[a-z0-9]$/;
export const domainPattern =
  /^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$/;

export type OrgProfileFormValues = {
  name: string;
  slug: string;
  primaryDomain: string;
  domainAllowlist: string;
  supportEmail: string;
  description: string;
};

export type WorkspaceDefaultsFormValues = {
  defaultMemberRole: "member" | "viewer";
  inviteOnly: boolean;
  allowedEmailDomains: string;
  defaultDocumentVisibility: "public" | "private";
  defaultCollection: string;
  retentionDays: string;
  sourceDownload: "all" | "admins" | "none";
  evaluationAccess: boolean;
  agenticAccess: boolean;
  mcpAccess: boolean;
  analyticsEnabled: boolean;
};

export const ingestionDefaultsSchema = z.object({
  allowedFileTypes: z.string().trim(),
  maxUploadSizeMb: z.string(),
  maxPageCount: z.string(),
  duplicateHandling: z.enum(["allow", "skip", "replace"]),
  autoIndex: z.boolean(),
  reindexPolicy: z.enum(["on_update", "manual"]),
  retryPolicy: z.enum(["never", "once", "three_times"]),
  defaultMetadataTags: z.string().trim(),
});

export type IngestionDefaultsFormValues = z.infer<
  typeof ingestionDefaultsSchema
>;

// ── Utility functions ─────────────────────────────────────────────────────────

export function isAdminLikeRole(role: AppRole | null | undefined): boolean {
  return role === "owner" || role === "admin";
}

export function fromList(list: string[]): string {
  return list.join(", ");
}

export function toList(csv: string): string[] {
  return csv
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

export function toNullableNumber(s: string): number | null {
  const trimmed = s.trim();
  if (!trimmed) return null;
  const n = Number(trimmed);
  return Number.isFinite(n) && n > 0 ? n : null;
}

export function formatDate(value: string | null): string {
  if (!value) return "Not available";
  try {
    return new Date(value).toLocaleDateString(undefined, {
      year: "numeric",
      month: "long",
      day: "numeric",
    });
  } catch {
    return value;
  }
}

export function profileToForm(p: OrganizationProfile): OrgProfileFormValues {
  return {
    name: p.name,
    slug: p.slug,
    primaryDomain: p.primary_domain ?? "",
    domainAllowlist: fromList(p.domain_allowlist),
    supportEmail: p.support_email ?? "",
    description: p.description ?? "",
  };
}

export function settingsToForm(
  s: OrganizationSettings,
): WorkspaceDefaultsFormValues {
  return {
    defaultMemberRole: s.default_member_role,
    inviteOnly: s.invite_only,
    allowedEmailDomains: fromList(s.allowed_email_domains),
    defaultDocumentVisibility: s.default_document_visibility,
    defaultCollection: s.default_collection ?? "",
    retentionDays: s.retention_days?.toString() ?? "",
    sourceDownload: s.source_download,
    evaluationAccess: s.evaluation_access,
    agenticAccess: s.agentic_access,
    mcpAccess: s.mcp_access,
    analyticsEnabled: s.analytics_enabled,
  };
}

export function ingestionToForm(
  d: IngestionDefaults,
): IngestionDefaultsFormValues {
  return {
    allowedFileTypes: fromList(d.allowed_file_types),
    maxUploadSizeMb: d.max_upload_size_mb?.toString() ?? "",
    maxPageCount: d.max_page_count?.toString() ?? "",
    duplicateHandling: d.duplicate_handling,
    autoIndex: d.auto_index,
    reindexPolicy: d.reindex_policy,
    retryPolicy: d.retry_policy,
    defaultMetadataTags: fromList(d.default_metadata_tags),
  };
}
