import { beforeEach, describe, expect, it } from "vitest";

import {
  importCasesSchema,
  normalizePageNumber,
  parseTagsString,
} from "@/lib/schemas/evaluation-datasets";
import {
  permissionsAccessChartsSchema,
  permissionsAccessRowListSchema,
  permissionsAccessSummarySchema,
} from "@/lib/schemas/permissions-access";
import {
  ragProfileConfigSchema,
  ragProfileCreateRequestSchema,
  ragProfileListResponseSchema,
  ragProfileUpdateRequestSchema,
  ragProfileVersionListResponseSchema,
  rollbackRagProfileRequestSchema,
} from "@/lib/schemas/rag-profiles";
import { chunkingProfileConfigSchema } from "@/lib/schemas/chunking-profiles";
import {
  createDefaultProfileUiPreferences,
  loadProfileUiPreferences,
  PROFILE_UI_STORAGE_KEY,
  saveProfileUiPreferences,
  toSettingsErrorState,
} from "@/lib/schemas/settings";

const UUID = "123e4567-e89b-42d3-a456-426614174000";

describe("rag profile schemas", () => {
  it("applies defaults for an empty config", () => {
    const parsed = ragProfileConfigSchema.parse({});
    expect(parsed).toMatchObject({
      top_k: 10,
      rerank_enabled: false,
      rerank_fallback_behavior: "original",
      confidence_threshold: 0,
      citation_strictness: "moderate",
      safety_mode: "standard",
    });
  });

  it("trims strings and turns blanks into null", () => {
    const parsed = ragProfileConfigSchema.parse({
      rerank_provider: "  cohere ",
      rerank_model: "   ",
      model_provider: "",
      model_name: " gpt ",
      prompt_template: "  hello  ",
    });
    expect(parsed.rerank_provider).toBe("cohere");
    expect(parsed.rerank_model).toBeNull();
    expect(parsed.model_provider).toBeNull();
    expect(parsed.model_name).toBe("gpt");
    expect(parsed.prompt_template).toBe("hello");
    expect(
      ragProfileConfigSchema.parse({ prompt_template: "  " }).prompt_template,
    ).toBeNull();
  });

  it("passes non-string values through the string preprocessors", () => {
    expect(
      ragProfileConfigSchema.safeParse({ rerank_provider: 5 }).success,
    ).toBe(false);
    expect(ragProfileConfigSchema.safeParse({ model_name: 5 }).success).toBe(
      false,
    );
    expect(
      ragProfileConfigSchema.safeParse({ prompt_template: 5 }).success,
    ).toBe(false);
    expect(
      ragProfileConfigSchema.parse({ rerank_provider: null }).rerank_provider,
    ).toBeNull();
  });

  it("treats blank numeric optionals as null and validates ranges", () => {
    const parsed = ragProfileConfigSchema.parse({
      rerank_timeout_seconds: "",
      rerank_batch_size: null,
      rerank_input_max_candidates: undefined,
      max_context_tokens: "2048",
      rerank_max_candidate_chars: "256",
    });
    expect(parsed.rerank_timeout_seconds).toBeNull();
    expect(parsed.rerank_batch_size).toBeNull();
    expect(parsed.rerank_input_max_candidates).toBeNull();
    expect(parsed.max_context_tokens).toBe(2048);
    expect(parsed.rerank_max_candidate_chars).toBe(256);
    expect(
      ragProfileConfigSchema.safeParse({ rerank_timeout_seconds: 0 }).success,
    ).toBe(false);
    expect(ragProfileConfigSchema.safeParse({ top_k: 101 }).success).toBe(
      false,
    );
    expect(ragProfileConfigSchema.safeParse({ safety_mode: "x" }).success).toBe(
      false,
    );
  });

  it("requires a name on create and validates update/rollback requests", () => {
    const bad = ragProfileCreateRequestSchema.safeParse({ name: "   " });
    expect(bad.success).toBe(false);
    expect(bad.success ? "" : bad.error.issues[0]?.message).toBe(
      "Profile name is required.",
    );
    expect(
      ragProfileCreateRequestSchema.parse({ name: " Default " }),
    ).toMatchObject({ name: "Default", set_as_default: false });
    expect(ragProfileUpdateRequestSchema.parse({})).toEqual({});
    expect(
      ragProfileUpdateRequestSchema.safeParse({ config: { top_k: 0 } }).success,
    ).toBe(false);
    const rollback = rollbackRagProfileRequestSchema.safeParse({
      version_number: 0,
    });
    expect(rollback.success).toBe(false);
    expect(rollback.success ? "" : rollback.error.issues[0]?.message).toBe(
      "Version number must be at least 1.",
    );
    expect(
      rollbackRagProfileRequestSchema.parse({ version_number: 2 }),
    ).toEqual({ version_number: 2 });
  });

  it("parses list and version-list responses", () => {
    const profile = {
      profile_id: UUID,
      organization_id: UUID,
      name: "p",
      description: null,
      config: {},
      is_default: true,
      is_archived: false,
      version: 1,
      created_by_id: null,
      updated_by_id: null,
      created_at: "t",
      updated_at: "t",
    };
    const list = ragProfileListResponseSchema.parse({
      items: [profile],
      total: 1,
      limit: 10,
      offset: 0,
    });
    expect(list.items[0].config.top_k).toBe(10);
    const versions = ragProfileVersionListResponseSchema.parse({
      items: [
        {
          version_id: UUID,
          rag_profile_id: UUID,
          version_number: 1,
          config_snapshot: {},
          change_note: null,
          changed_by_id: null,
          created_at: "t",
        },
      ],
      total: 1,
    });
    expect(versions.items[0].config_snapshot.safety_mode).toBe("standard");
    expect(
      ragProfileListResponseSchema.safeParse({ items: [{}], total: 1 }).success,
    ).toBe(false);
  });
});

describe("permissions access schemas", () => {
  it("parses summary, charts and row lists", () => {
    const summary = {
      total_users: 1,
      admin_users: 1,
      external_users: 0,
      external_users_is_heuristic: true,
      broad_access_users: 0,
      permission_conflicts_open: 0,
      orphaned_grants: 0,
      expired_active_grants: 0,
      connector_acl_mismatches: 0,
      resources_without_owner: 0,
      unauthorized_access_attempts: 0,
      generated_at: "t",
    };
    expect(permissionsAccessSummarySchema.parse(summary)).toEqual(summary);
    expect(
      permissionsAccessSummarySchema.safeParse({ ...summary, total_users: 1.5 })
        .success,
    ).toBe(false);

    const charts = {
      users_by_role: [{ role: "admin", count: 1 }],
      access_distribution: [{ access_source: "direct", count: 2 }],
      conflicts_by_resource_type: [{ resource_type: "document", count: 3 }],
      broad_access_users: [
        { user_id: "u", name: "n", email: "e", role: "r", reason: "x" },
      ],
      failed_access_attempts: [{ date: "d", count: 1 }],
      generated_at: "t",
    };
    expect(permissionsAccessChartsSchema.parse(charts)).toEqual(charts);

    const row = {
      id: "1",
      user_id: null,
      user_name: null,
      user_email: null,
      role: null,
      team: null,
      resource_id: null,
      resource_type: "document",
      resource_label: null,
      access_level: "read",
      access_source: "direct",
      conflict_status: null,
      last_access: null,
      grant_id: null,
      conflict_id: null,
    };
    expect(
      permissionsAccessRowListSchema.parse({
        items: [row],
        total: 1,
        page: 1,
        page_size: 25,
      }).items,
    ).toEqual([row]);
    expect(
      permissionsAccessRowListSchema.safeParse({
        items: [{ ...row, resource_type: undefined }],
        total: 1,
        page: 1,
        page_size: 25,
      }).success,
    ).toBe(false);
  });
});

describe("evaluation dataset helpers", () => {
  it("dedupes and trims tags", () => {
    expect(parseTagsString(" a, b ,a,, c ")).toEqual(["a", "b", "c"]);
    expect(parseTagsString("")).toEqual([]);
  });

  it("normalizes page numbers", () => {
    expect(normalizePageNumber("  ")).toBeNull();
    expect(normalizePageNumber("abc")).toBeNull();
    expect(normalizePageNumber("0")).toBeNull();
    expect(normalizePageNumber(" 7 ")).toBe(7);
  });

  it("defaults skip_duplicates and rejects empty import data", () => {
    expect(importCasesSchema.safeParse({ data: "" }).success).toBe(false);
    const ok = importCasesSchema.safeParse({ format: "json", data: "[]" });
    expect(ok.success).toBe(true);
    expect(ok.data?.skip_duplicates).toBe(true);
  });
});

describe("chunking profile config", () => {
  it("normalizes blank language to null and enforces overlap < size", () => {
    const base = {
      strategy: "recursive",
      chunk_size_tokens: 500,
      chunk_overlap_tokens: 50,
    };
    expect(
      chunkingProfileConfigSchema.parse({ ...base, language: "  " }).language,
    ).toBeNull();
    expect(
      chunkingProfileConfigSchema.parse({ ...base, language: " en " }).language,
    ).toBe("en");
    const bad = chunkingProfileConfigSchema.safeParse({
      ...base,
      chunk_overlap_tokens: 500,
    });
    expect(bad.success).toBe(false);
    expect(bad.success ? "" : bad.error.issues[0]?.message).toMatch(
      /smaller than chunk_size_tokens/,
    );
  });
});

describe("settings error state and UI preferences", () => {
  beforeEach(() => window.localStorage.clear());

  it("maps error shapes to UI states", () => {
    expect(toSettingsErrorState(null)).toEqual({ kind: "none" });
    expect(toSettingsErrorState("boom")).toEqual({
      kind: "error",
      message: "Something went wrong. Please try again.",
    });
    expect(
      toSettingsErrorState({ name: "ApiClientError", status: 403 }),
    ).toEqual({ kind: "forbidden" });
    expect(
      toSettingsErrorState({ name: "ApiClientError", status: 429 }),
    ).toEqual({ kind: "rate_limited" });
    expect(
      toSettingsErrorState({
        name: "ApiClientError",
        status: 500,
        userMessage: "Nope",
      }),
    ).toEqual({ kind: "error", message: "Nope" });
    expect(toSettingsErrorState({ name: "ApiClientError" })).toEqual({
      kind: "error",
      message: "Something went wrong. Please try again.",
    });
    expect(
      toSettingsErrorState({ name: "BillingEndpointUnavailableError" }),
    ).toEqual({ kind: "unavailable" });
    expect(toSettingsErrorState({ name: 5 })).toEqual({
      kind: "error",
      message: "Something went wrong. Please try again.",
    });
  });

  it("round-trips UI preferences and falls back on bad stored data", () => {
    const defaults = createDefaultProfileUiPreferences();
    expect(loadProfileUiPreferences()).toEqual(defaults);
    const prefs = { ...defaults, language: "de" };
    saveProfileUiPreferences(prefs);
    expect(loadProfileUiPreferences()).toEqual(prefs);
    window.localStorage.setItem(PROFILE_UI_STORAGE_KEY, "{bad");
    expect(loadProfileUiPreferences()).toEqual(defaults);
    window.localStorage.setItem(
      PROFILE_UI_STORAGE_KEY,
      JSON.stringify({ ...defaults, language: "" }),
    );
    expect(loadProfileUiPreferences()).toEqual(defaults);
    // The theme choice is gone; whoever stored one keeps everything else.
    window.localStorage.setItem(
      PROFILE_UI_STORAGE_KEY,
      JSON.stringify({ ...prefs, timezone: "Asia/Tokyo", theme: "dark" }),
    );
    expect(loadProfileUiPreferences()).toEqual({
      ...prefs,
      timezone: "Asia/Tokyo",
    });
  });

  it("is inert without a window", () => {
    const defaults = createDefaultProfileUiPreferences();
    const w = window;
    // @ts-expect-error simulate SSR
    delete globalThis.window;
    try {
      expect(loadProfileUiPreferences()).toEqual(defaults);
      expect(() => saveProfileUiPreferences(defaults)).not.toThrow();
    } finally {
      globalThis.window = w;
    }
    expect(window.localStorage.getItem(PROFILE_UI_STORAGE_KEY)).toBeNull();
  });
});
