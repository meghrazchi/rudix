import { describe, expect, it, vi } from "vitest";

import {
  formatDate,
  ingestionToForm,
  profileToForm,
  settingsToForm,
  toNullableNumber,
} from "@/components/settings/organization/orgSettingsShared";

describe("organization settings helpers", () => {
  it("accepts only positive finite numbers", () => {
    expect(toNullableNumber("  ")).toBeNull();
    expect(toNullableNumber("abc")).toBeNull();
    expect(toNullableNumber("0")).toBeNull();
    expect(toNullableNumber("-3")).toBeNull();
    expect(toNullableNumber(" 30 ")).toBe(30);
  });

  it("formats missing dates and falls back to the raw value", () => {
    expect(formatDate(null)).toBe("Not available");
    vi.spyOn(Date.prototype, "toLocaleDateString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    expect(formatDate("2026-01-02")).toBe("2026-01-02");
  });

  it("maps missing optional values to empty form fields", () => {
    expect(
      profileToForm({
        id: null,
        name: "Acme",
        slug: "acme",
        primary_domain: null,
        domain_allowlist: ["a.com", "b.com"],
        support_email: null,
        description: null,
        created_at: null,
        plan: null,
      }),
    ).toEqual({
      name: "Acme",
      slug: "acme",
      primaryDomain: "",
      domainAllowlist: "a.com, b.com",
      supportEmail: "",
      description: "",
    });
    const settings = settingsToForm({
      default_member_role: "viewer",
      invite_only: true,
      allowed_email_domains: [],
      default_document_visibility: "public",
      default_collection: "general",
      retention_days: 30,
      source_download: "none",
      evaluation_access: false,
      agentic_access: false,
      mcp_access: false,
      analytics_enabled: false,
    });
    expect(settings.defaultCollection).toBe("general");
    expect(settings.retentionDays).toBe("30");
    const ingestion = ingestionToForm({
      allowed_file_types: [],
      max_upload_size_mb: 10,
      max_page_count: null,
      duplicate_handling: "allow",
      auto_index: false,
      reindex_policy: "manual",
      retry_policy: "never",
      default_metadata_tags: ["x"],
    });
    expect(ingestion.maxUploadSizeMb).toBe("10");
    expect(ingestion.maxPageCount).toBe("");
  });
});
