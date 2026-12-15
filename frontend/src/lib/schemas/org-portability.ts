import { z } from "zod";

// Full organization export and import (1.7.0, R17-10). Passphrases only ever
// live in the form schemas below; no response schema has a field for one.

export const MIN_PASSPHRASE_LENGTH = 12;
export const MAX_PASSPHRASE_LENGTH = 1024;
export const DATE_SCOPES = ["chat", "usage", "audit"] as const;
export type DateScope = (typeof DATE_SCOPES)[number];

export const exportFormSchema = z
  .object({
    strict: z.boolean(),
    freeze: z.boolean(),
    includeObjects: z.boolean(),
    includeVectors: z.boolean(),
    includeGraph: z.boolean(),
    excludeEvaluationResults: z.boolean(),
    dateFrom: z.string(),
    dateTo: z.string(),
    dateScopes: z.array(z.enum(DATE_SCOPES)),
    passphrase: z
      .string()
      .min(MIN_PASSPHRASE_LENGTH, "passphraseShort")
      .max(MAX_PASSPHRASE_LENGTH, "passphraseLong"),
    passphraseConfirm: z.string(),
    understood: z.boolean().refine((value) => value, "understoodRequired"),
  })
  .superRefine((value, ctx) => {
    if (value.passphrase !== value.passphraseConfirm) {
      ctx.addIssue({
        code: "custom",
        path: ["passphraseConfirm"],
        message: "passphraseMismatch",
      });
    }
    if (value.dateFrom && value.dateTo && value.dateFrom > value.dateTo) {
      ctx.addIssue({
        code: "custom",
        path: ["dateTo"],
        message: "dateRange",
      });
    }
    if ((value.dateFrom || value.dateTo) && value.dateScopes.length === 0) {
      ctx.addIssue({
        code: "custom",
        path: ["dateScopes"],
        message: "dateScopes",
      });
    }
  });
export type ExportFormValues = z.infer<typeof exportFormSchema>;

export const EXPORT_FORM_DEFAULTS: ExportFormValues = {
  strict: false,
  freeze: false,
  includeObjects: true,
  includeVectors: true,
  includeGraph: true,
  excludeEvaluationResults: false,
  dateFrom: "",
  dateTo: "",
  dateScopes: ["chat", "usage", "audit"],
  passphrase: "",
  passphraseConfirm: "",
  understood: false,
};

export const importPassphraseSchema = z.object({
  passphrase: z.string().min(1, "required").max(MAX_PASSPHRASE_LENGTH),
});
export type ImportPassphraseValues = z.infer<typeof importPassphraseSchema>;

const emailSchema = z.string().trim().email();

export const importApplyFormSchema = z.object({
  passphrase: z.string().min(1, "required").max(MAX_PASSPHRASE_LENGTH),
  allowExisting: z.string().refine(
    (raw) =>
      raw
        .split(/[\s,;]+/)
        .filter(Boolean)
        .every((item) => emailSchema.safeParse(item).success),
    "emails",
  ),
  sendSetPasswordEmails: z.boolean(),
});
export type ImportApplyFormValues = z.infer<typeof importApplyFormSchema>;

export function parseEmailList(raw: string): string[] {
  return Array.from(new Set(raw.split(/[\s,;]+/).filter(Boolean)));
}

export const importMappingSchema = z.object({
  members: z.record(z.string(), z.string().nullable()).optional(),
  reassign_to: z.string().optional(),
});
export type ImportMapping = z.infer<typeof importMappingSchema>;

const nullableString = z
  .string()
  .nullish()
  .transform((v) => v ?? null);

export const portabilityIssueSchema = z.object({
  section: z.string().optional().default(""),
  path: z.string().optional(),
  code: z.string(),
  message: z.string(),
});

export const portabilityJobSchema = z.object({
  job_id: z.string(),
  organization_id: z.string().optional(),
  job_type: z.enum(["export", "import"]),
  status: z.string(),
  kind: z.string().optional().default("metadata_v1"),
  stage: nullableString,
  progress: z
    .record(z.string(), z.unknown())
    .nullish()
    .transform((v) => v ?? null),
  cancel_requested_at: nullableString,
  archive_sha256: nullableString,
  format_version: nullableString,
  target_organization_id: nullableString,
  artifact_filename: nullableString,
  artifact_size_bytes: z
    .number()
    .nullish()
    .transform((v) => v ?? null),
  error_message: nullableString,
  created_at: z.string(),
  expires_at: nullableString,
  completed_at: nullableString,
  download_available: z.boolean().default(false),
  validation_errors: z.array(portabilityIssueSchema).default([]),
  warnings: z.array(portabilityIssueSchema).default([]),
  parameters: z.record(z.string(), z.unknown()).default({}),
});
export type OrgPortabilityJob = z.infer<typeof portabilityJobSchema>;

export const portabilityJobListSchema = z.object({
  items: z.array(portabilityJobSchema),
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
});
export type OrgPortabilityJobList = z.infer<typeof portabilityJobListSchema>;

export const jobAcceptedSchema = z.object({ job: portabilityJobSchema });

export const uploadStatusSchema = z.object({
  job_id: z.string(),
  received: z.number(),
  total: z.number().nullable(),
  complete: z.boolean(),
  sha256: z.string().nullable(),
  max_chunk_bytes: z.number().int().positive(),
  min_part_bytes: z.number().int().positive(),
});
export type ImportUploadStatus = z.infer<typeof uploadStatusSchema>;

const reportIssueSchema = z.object({
  code: z.string(),
  severity: z.enum(["error", "warning", "info"]),
  message: z.string(),
  table: nullableString,
  column: nullableString,
  count: z
    .number()
    .nullish()
    .transform((v) => v ?? null),
});
export type ImportReportIssue = z.infer<typeof reportIssueSchema>;

const followUpSchema = z.object({
  code: z.string(),
  message: z.string(),
  count: z
    .number()
    .nullish()
    .transform((v) => v ?? null),
});
export type ImportFollowUp = z.infer<typeof followUpSchema>;

const embeddingPlanSchema = z.object({
  decision: z.enum(["reuse", "re_embed", "none"]),
  reason: z.string().default(""),
  vector_points: z.number().default(0),
  chunks_to_embed: z.number().default(0),
});

const organizationPlanSchema = z.object({
  name: nullableString,
  slug: nullableString,
  slug_conflict: z.boolean().default(false),
  suggested_slug: nullableString,
  domains: z.array(z.string()).default([]),
  domain_conflict_count: z.number().default(0),
});

const identityPlanSchema = z.object({
  users_in_archive: z.number().default(0),
  matched: z.number().default(0),
  to_create: z.number().default(0),
});

const importPlanSchema = z.object({
  id_mode: z.enum(["preserve", "remap"]),
  organization: organizationPlanSchema.default({
    name: null,
    slug: null,
    slug_conflict: false,
    suggested_slug: null,
    domains: [],
    domain_conflict_count: 0,
  }),
  tables: z
    .array(
      z.object({
        table: z.string(),
        rows_in_archive: z.number(),
        to_create: z.number(),
      }),
    )
    .default([]),
  embedding: embeddingPlanSchema,
  identity: identityPlanSchema.default({
    users_in_archive: 0,
    matched: 0,
    to_create: 0,
  }),
  follow_ups: z.array(followUpSchema).default([]),
});

export const importReportSchema = z.object({
  ok: z.boolean(),
  archive: z
    .object({
      format_version: nullableString,
      exported_at: nullableString,
      total_rows: z.number().default(0),
      partial: z.boolean().default(false),
    })
    .default({
      format_version: null,
      exported_at: null,
      total_rows: 0,
      partial: false,
    }),
  errors: z.array(reportIssueSchema).default([]),
  warnings: z.array(reportIssueSchema).default([]),
  infos: z.array(reportIssueSchema).default([]),
  plan: importPlanSchema.nullish().transform((v) => v ?? null),
});
export type ImportReport = z.infer<typeof importReportSchema>;

export const importJobViewSchema = z.object({
  job: portabilityJobSchema,
  upload: uploadStatusSchema.nullish().transform((v) => v ?? null),
  report: importReportSchema.nullish().transform((v) => v ?? null),
});
export type ImportJobView = z.infer<typeof importJobViewSchema>;
