import { apiRequest } from "@/lib/api/request";
import {
  agentsSchema,
  issueDetailSchema,
  issueListSchema,
  issueNoteSchema,
  monitoringNoticeSchema,
  policyListSchema,
  policyResponseSchema,
  protectSettingsSchema,
  timelineSchema,
  topicsSchema,
  trendsSchema,
  type AiIssueDetail,
  type AiIssuePage,
  type AiPolicy,
  type IssueSource,
  type IssueStatus,
  type IssueTrends,
  type MonitoringNotice,
  type PolicyList,
  type ProtectSettings,
  type Severity,
  type SourceTrends,
  type ThreatType,
  type TimelinePage,
  type TopicTrends,
} from "@/lib/schemas/ai-security";
import type { PolicyBody } from "@/lib/schemas/protect-forms";

// AI Protect: issues, detection policies, insights, settings (1.9.0, R19-10).
// Reading an issue and showing its text are audited by the backend, so neither
// is prefetched or refetched on its own.

const BASE = "/ai-security";
const ISSUES = `${BASE}/issues`;
const id = encodeURIComponent;

export type IssueFilters = {
  status?: IssueStatus;
  severity?: Severity;
  threat_type?: ThreatType;
  source?: IssueSource;
  policy_id?: string;
  seen_from?: string;
};

export async function listAiIssues(
  filters: IssueFilters,
  page: { cursor?: string; limit: number },
): Promise<AiIssuePage> {
  return issueListSchema.parse(
    await apiRequest<unknown>(ISSUES, { query: { ...filters, ...page } }),
  );
}

export async function getAiIssue(issueId: string): Promise<AiIssueDetail> {
  return issueDetailSchema.parse(
    await apiRequest<unknown>(`${ISSUES}/${id(issueId)}`),
  );
}

export async function getAiIssueTimeline(
  issueId: string,
  options: { includeContent: boolean; cursor?: string },
): Promise<TimelinePage> {
  const data = await apiRequest<{ steps: unknown; next_cursor: unknown }>(
    `${ISSUES}/${id(issueId)}/timeline`,
    {
      query: {
        include_content: options.includeContent,
        cursor: options.cursor,
      },
    },
  );
  return timelineSchema.parse({
    items: data.steps,
    next_cursor: data.next_cursor,
  });
}

export async function updateAiIssue(
  issueId: string,
  changes: {
    status?: IssueStatus;
    severity?: Severity;
    assignee_user_id?: string | null;
    resolution_note?: string;
  },
): Promise<AiIssueDetail> {
  return issueDetailSchema.parse(
    await apiRequest<unknown>(`${ISSUES}/${id(issueId)}`, {
      method: "PATCH",
      json: changes,
    }),
  );
}

export async function addAiIssueNote(
  issueId: string,
  body: string,
): Promise<void> {
  issueNoteSchema.parse(
    await apiRequest<unknown>(`${ISSUES}/${id(issueId)}/notes`, {
      method: "POST",
      json: { body },
    }),
  );
}

export async function listAiPolicies(): Promise<PolicyList> {
  return policyListSchema.parse(await apiRequest<unknown>(`${BASE}/policies`));
}

/** `target` is the policy that changes, or the detector of a new one. */
export async function saveAiPolicy(
  target: { policy: AiPolicy } | { detector: string },
  body: PolicyBody,
): Promise<AiPolicy> {
  const existing = "policy" in target ? target.policy : null;
  return policyResponseSchema.parse(
    await apiRequest<unknown>(
      existing ? `${BASE}/policies/${id(existing.id)}` : `${BASE}/policies`,
      {
        method: existing ? "PUT" : "POST",
        json: existing
          ? { ...body, version: existing.version }
          : { ...body, ...target },
      },
    ),
  );
}

export async function getIssueTrends(days: number): Promise<IssueTrends> {
  return trendsSchema.parse(
    await apiRequest<unknown>(`${BASE}/insights/trends`, { query: { days } }),
  );
}

export async function getTopicTrends(days: number): Promise<TopicTrends> {
  return topicsSchema.parse(
    await apiRequest<unknown>(`${BASE}/insights/topics`, { query: { days } }),
  );
}

export async function getSourceTrends(days: number): Promise<SourceTrends> {
  return agentsSchema.parse(
    await apiRequest<unknown>(`${BASE}/insights/agents`, { query: { days } }),
  );
}

export async function getProtectSettings(): Promise<ProtectSettings> {
  return protectSettingsSchema.parse(
    await apiRequest<unknown>(`${BASE}/settings`),
  );
}

export async function updateProtectSettings(values: {
  event_retention_days: number | null;
  issue_retention_days: number | null;
  show_monitoring_notice: boolean;
}): Promise<ProtectSettings> {
  return protectSettingsSchema.parse(
    await apiRequest<unknown>(`${BASE}/settings`, {
      method: "PUT",
      json: values,
    }),
  );
}

export async function getMonitoringNotice(): Promise<MonitoringNotice> {
  return monitoringNoticeSchema.parse(
    await apiRequest<unknown>(`${BASE}/notice`, { retry: false }),
  );
}
