import { queryKeys } from "@/lib/api/query";

/** Query keys of the AI Protect pages. */
export const protectKeys = {
  ...queryKeys.protect,
  issues: (filters: Record<string, unknown>) =>
    ["protect", "issues", filters] as const,
  issue: (issueId: string) => ["protect", "issue", issueId] as const,
  timeline: (issueId: string, withContent: boolean) =>
    ["protect", "timeline", issueId, withContent] as const,
  insights: (kind: string, days: number) =>
    ["protect", "insights", kind, days] as const,
  policies: ["protect", "policies"] as const,
  settings: ["protect", "settings"] as const,
  notice: ["protect", "notice"] as const,
  members: ["protect", "members"] as const,
  detectors: ["protect", "detectors"] as const,
  scanPolicies: ["protect", "scan-policies"] as const,
  scanInsights: ["protect", "scan-insights"] as const,
  findingLists: ["protect", "findings"] as const,
  findings: (filters: Record<string, unknown>) =>
    ["protect", "findings", filters] as const,
  scopeLabels: ["protect", "scope-labels"] as const,
  scopeLabel: (labelId: string) => ["protect", "scope-label", labelId] as const,
  collectionLabels: (collectionId: string) =>
    ["protect", "collection-labels", collectionId] as const,
  metadataFields: ["protect", "metadata-fields"] as const,
};
