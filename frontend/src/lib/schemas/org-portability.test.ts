import { describe, expect, it } from "vitest";

import {
  EXPORT_FORM_DEFAULTS,
  exportFormSchema,
  importApplyFormSchema,
  importJobViewSchema,
  importMappingSchema,
  importPassphraseSchema,
  parseEmailList,
  portabilityJobSchema,
} from "@/lib/schemas/org-portability";

const VALID = {
  ...EXPORT_FORM_DEFAULTS,
  passphrase: "twelve chars!",
  passphraseConfirm: "twelve chars!",
  understood: true,
};

function messages(values: unknown): string[] {
  const result = exportFormSchema.safeParse(values);
  return result.success
    ? []
    : result.error.issues.map((issue) => issue.message);
}

describe("exportFormSchema", () => {
  it("accepts a complete form and a date range with scopes", () => {
    expect(messages(VALID)).toEqual([]);
    expect(
      messages({ ...VALID, dateFrom: "2026-01-01", dateTo: "2026-01-01" }),
    ).toEqual([]);
  });

  it.each([
    [{ passphrase: "short", passphraseConfirm: "short" }, "passphraseShort"],
    [
      { passphrase: "x".repeat(1025), passphraseConfirm: "x".repeat(1025) },
      "passphraseLong",
    ],
    [{ passphraseConfirm: "different one!" }, "passphraseMismatch"],
    [{ understood: false }, "understoodRequired"],
    [{ dateFrom: "2026-02-01", dateTo: "2026-01-01" }, "dateRange"],
    [{ dateFrom: "2026-02-01", dateScopes: [] }, "dateScopes"],
    [{ dateTo: "2026-02-01", dateScopes: [] }, "dateScopes"],
  ])("rejects %j", (patch, message) => {
    expect(messages({ ...VALID, ...patch })).toContain(message);
  });

  it("allows empty scopes without a date range", () => {
    expect(messages({ ...VALID, dateScopes: [] })).toEqual([]);
  });
});

describe("import form schemas", () => {
  it("requires a passphrase", () => {
    expect(importPassphraseSchema.safeParse({ passphrase: "" }).success).toBe(
      false,
    );
    expect(importPassphraseSchema.safeParse({ passphrase: "x" }).success).toBe(
      true,
    );
  });

  it("validates the email list and dedupes it", () => {
    const base = { passphrase: "x", sendSetPasswordEmails: false };
    expect(
      importApplyFormSchema.safeParse({ ...base, allowExisting: "" }).success,
    ).toBe(true);
    expect(
      importApplyFormSchema.safeParse({
        ...base,
        allowExisting: "a@b.co, c@d.co",
      }).success,
    ).toBe(true);
    expect(
      importApplyFormSchema.safeParse({ ...base, allowExisting: "a@b.co nope" })
        .success,
    ).toBe(false);
    expect(parseEmailList(" a@b.co;a@b.co\nc@d.co ")).toEqual([
      "a@b.co",
      "c@d.co",
    ]);
  });

  it("validates the mapping shape", () => {
    expect(importMappingSchema.safeParse({}).success).toBe(true);
    expect(
      importMappingSchema.safeParse({
        members: { "a@b.co": null, "c@d.co": "e@f.co" },
        reassign_to: "g@h.co",
      }).success,
    ).toBe(true);
    expect(importMappingSchema.safeParse({ members: [1] }).success).toBe(false);
  });
});

describe("response schemas", () => {
  const job = {
    job_id: "j",
    job_type: "import",
    status: "queued",
    created_at: "2026-12-01T00:00:00Z",
  };

  it("fills the additive job fields with safe defaults", () => {
    const parsed = portabilityJobSchema.parse(job);
    expect(parsed).toMatchObject({
      kind: "metadata_v1",
      stage: null,
      progress: null,
      download_available: false,
      parameters: {},
      warnings: [],
    });
  });

  it("keeps present values and tolerates nulls", () => {
    const parsed = portabilityJobSchema.parse({
      ...job,
      stage: "tables",
      progress: { rows: 1 },
      artifact_size_bytes: 5,
      warnings: [{ code: "w", message: "m" }],
    });
    expect(parsed.stage).toBe("tables");
    expect(parsed.progress).toEqual({ rows: 1 });
    expect(parsed.artifact_size_bytes).toBe(5);
    expect(parsed.warnings[0]?.section).toBe("");
    expect(
      portabilityJobSchema.parse({ ...job, stage: null, progress: null }).stage,
    ).toBeNull();
  });

  it("parses an import view with and without a report", () => {
    expect(importJobViewSchema.parse({ job }).report).toBeNull();
    const parsed = importJobViewSchema.parse({
      job,
      upload: null,
      report: {
        ok: false,
        archive: { format_version: "2", exported_at: null },
        errors: [{ code: "c", severity: "error", message: "m", count: 3 }],
        plan: null,
      },
    });
    expect(parsed.report?.archive.total_rows).toBe(0);
    expect(parsed.report?.errors[0]).toMatchObject({ table: null, count: 3 });
    expect(parsed.report?.plan).toBeNull();
  });
});
