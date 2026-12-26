import { z } from "zod";

// AI security issues, detection policies, insights, and settings (1.9.0, R19-10).
// The lists follow the backend enums in `app/models/ai_security.py`.

export const DETECTOR_KEYS = [
  "cross_scope_exposure",
  "mass_destructive_writes",
  "data_harvesting",
  "broad_sharing",
  "restricted_topic",
  "sensitive_output",
] as const;
export const THREAT_TYPES = [
  "sensitive_data_exfiltration",
  "mass_destructive_writes",
  "data_harvesting",
  "broad_sharing",
  "restricted_topic",
  "sensitive_data_in_output",
] as const;
export const SEVERITIES = ["low", "medium", "high", "critical"] as const;
export const ISSUE_STATUSES = [
  "open",
  "acknowledged",
  "resolved",
  "false_positive",
] as const;
export const ISSUE_SOURCES = ["assistant", "agent", "mcp"] as const;
export const POLICY_ACTIONS = [
  "record",
  "alert",
  "require_approval",
  "block",
] as const;
export const POLICY_TARGETS = ["all", "agents", "assistant"] as const;

export type DetectorKey = (typeof DETECTOR_KEYS)[number];
export type ThreatType = (typeof THREAT_TYPES)[number];
export type Severity = (typeof SEVERITIES)[number];
export type IssueStatus = (typeof ISSUE_STATUSES)[number];
export type IssueSource = (typeof ISSUE_SOURCES)[number];
export type PolicyAction = (typeof POLICY_ACTIONS)[number];

const personSchema = z.object({
  user_id: z.string(),
  display_name: z.string().nullable(),
});

const issueSummarySchema = z.object({
  id: z.string(),
  title: z.string(),
  detector: z.enum(DETECTOR_KEYS),
  threat_type: z.enum(THREAT_TYPES),
  severity: z.enum(SEVERITIES),
  status: z.enum(ISSUE_STATUSES),
  source: z.enum(ISSUE_SOURCES),
  policy_id: z.string().nullable(),
  actor_label: z.string().nullable(),
  assignee: personSchema.nullable(),
  first_seen_at: z.string(),
  last_seen_at: z.string(),
  event_count: z.number(),
  resource_count: z.number(),
  out_of_scope_resource_count: z.number(),
});
export type AiIssue = z.infer<typeof issueSummarySchema>;

export const issueListSchema = z.object({
  items: z.array(issueSummarySchema),
  next_cursor: z.string().nullable(),
});
export type AiIssuePage = z.infer<typeof issueListSchema>;

export const issueNoteSchema = z.object({
  id: z.string(),
  author: personSchema.nullable(),
  body: z.string(),
  created_at: z.string(),
});

export const issueDetailSchema = issueSummarySchema.extend({
  actor: personSchema.nullable(),
  agent_run_id: z.string().nullable(),
  chat_session_id: z.string().nullable(),
  resolution_note: z.string().nullable(),
  resolved_at: z.string().nullable(),
  resources: z.array(
    z.object({
      document_id: z.string(),
      title: z.string(),
      out_of_scope: z.boolean(),
    }),
  ),
  hidden_resource_count: z.number(),
  notes: z.array(issueNoteSchema),
});
export type AiIssueDetail = z.infer<typeof issueDetailSchema>;

const timelineStepSchema = z.object({
  event_id: z.string(),
  sequence: z.number(),
  occurred_at: z.string(),
  tag: z.string().nullable(),
  available: z.boolean(),
  kind: z.string().nullable(),
  surface: z.string().nullable(),
  outcome: z.string().nullable(),
  tool_name: z.string().nullable(),
  destination_type: z.string().nullable(),
  audience_kind: z.string().nullable(),
  audience_size: z.number().nullable(),
  document_count: z.number(),
  sensitive_finding_count: z.number(),
  documents: z.array(z.object({ document_id: z.string(), title: z.string() })),
  content: z
    .object({
      prompt: z.string().nullable(),
      answer: z.string().nullable(),
      tool_arguments: z.string().nullable(),
      tool_output: z.string().nullable(),
      truncated: z.boolean(),
    })
    .nullable(),
});
export type TimelineStep = z.infer<typeof timelineStepSchema>;

export const timelineSchema = z.object({
  items: z.array(timelineStepSchema),
  next_cursor: z.string().nullable(),
});
export type TimelinePage = z.infer<typeof timelineSchema>;

/** Pydantic's JSON Schema of one threshold; only what the form needs. */
const thresholdSchema = z.object({
  type: z.string().optional(),
  minimum: z.number().optional(),
  maximum: z.number().optional(),
});
export type ThresholdRule = z.infer<typeof thresholdSchema>;

const policySchema = z.object({
  id: z.string(),
  name: z.string(),
  detector: z.enum(DETECTOR_KEYS),
  is_builtin: z.boolean(),
  enabled: z.boolean(),
  severity: z.enum(SEVERITIES),
  thresholds: z.record(z.string(), z.unknown()),
  applies_to: z.enum(POLICY_TARGETS),
  action: z.enum(POLICY_ACTIONS),
  version: z.number(),
});
export type AiPolicy = z.infer<typeof policySchema>;

const policyDetectorSchema = z.object({
  key: z.enum(DETECTOR_KEYS),
  available: z.boolean(),
  default_severity: z.enum(SEVERITIES).nullable(),
  default_thresholds: z.record(z.string(), z.unknown()),
  threshold_schema: z.object({
    properties: z.record(z.string(), thresholdSchema).default({}),
  }),
  actions: z.array(z.enum(POLICY_ACTIONS)),
});
export type PolicyDetector = z.infer<typeof policyDetectorSchema>;

export const policyResponseSchema = policySchema;
export const policyListSchema = z.object({
  items: z.array(policySchema),
  detectors: z.array(policyDetectorSchema),
  inline_guard_enabled: z.boolean(),
});
export type PolicyList = z.infer<typeof policyListSchema>;

const period = {
  first_day: z.string(),
  last_day: z.string(),
  days_without_data: z.number(),
  total: z.number(),
};
const threatCounts = z.partialRecord(z.enum(THREAT_TYPES), z.number());

export const trendsSchema = z.object({
  ...period,
  by_threat_type: threatCounts,
  days: z.array(
    z.object({
      day: z.string(),
      state: z.enum(["data", "no_data"]),
      issues: z.number().nullable(),
      by_threat_type: threatCounts.nullable(),
    }),
  ),
});
export type IssueTrends = z.infer<typeof trendsSchema>;

export const topicsSchema = z.object({
  ...period,
  days: z.array(
    z.object({
      day: z.string(),
      state: z.enum(["data", "no_data"]),
      high: z.number().nullable(),
      medium: z.number().nullable(),
    }),
  ),
  topics: z.array(
    z.object({
      topic_id: z.string(),
      name: z.string().nullable(),
      high: z.number(),
      medium: z.number(),
    }),
  ),
});
export type TopicTrends = z.infer<typeof topicsSchema>;

export const agentsSchema = z.object({
  ...period,
  sources: z.array(
    z.object({
      source: z.enum(ISSUE_SOURCES),
      issues: z.number(),
      policies: z.array(
        z.object({
          policy_id: z.string().nullable(),
          name: z.string().nullable(),
          detector: z.enum(DETECTOR_KEYS).nullable(),
          issues: z.number(),
        }),
      ),
    }),
  ),
});
export type SourceTrends = z.infer<typeof agentsSchema>;

export const protectSettingsSchema = z.object({
  monitoring_enabled: z.boolean(),
  event_retention_days: z.number(),
  issue_retention_days: z.number(),
  event_retention_is_default: z.boolean(),
  issue_retention_is_default: z.boolean(),
  show_monitoring_notice: z.boolean(),
});
export type ProtectSettings = z.infer<typeof protectSettingsSchema>;

export const monitoringNoticeSchema = z.object({
  show: z.boolean(),
  event_retention_days: z.number().nullable(),
});
export type MonitoringNotice = z.infer<typeof monitoringNoticeSchema>;
