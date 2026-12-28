import { z } from "zod";

// Content detectors, data scans, findings, and scope labels (1.9.0, R19-10).
// Findings hold counts and places only: matched text never reaches the browser.

export const DETECTOR_KINDS = [
  "builtin_pii",
  "regex",
  "keywords",
  "topic",
] as const;
export const CONFIDENCES = ["low", "medium", "high"] as const;
export const SCAN_SCOPES = ["all", "collections", "connector_sources"] as const;
export const SCAN_ACTIONS = [
  "allow",
  "warn",
  "restrict_from_ai",
  "quarantine",
  "reject",
] as const;
export const FINDING_STATUSES = ["open", "accepted", "remediated"] as const;

export type DetectorKind = (typeof DETECTOR_KINDS)[number];
export type Confidence = (typeof CONFIDENCES)[number];
export type ScanAction = (typeof SCAN_ACTIONS)[number];
export type FindingStatus = (typeof FINDING_STATUSES)[number];

export const contentDetectorSchema = z.object({
  id: z.string(),
  kind: z.enum(DETECTOR_KINDS),
  name: z.string(),
  config: z.record(z.string(), z.unknown()),
  enabled: z.boolean(),
  blocks_answers: z.boolean(),
  version: z.number(),
});
export type ContentDetector = z.infer<typeof contentDetectorSchema>;
export const contentDetectorListSchema = z.object({
  items: z.array(contentDetectorSchema),
});

export const detectorTestSchema = z.object({
  matched: z.boolean(),
  count: z.number(),
  confidence: z.enum(CONFIDENCES).nullable(),
  categories: z.record(z.string(), z.number()),
  error: z.string().nullable(),
});
export type DetectorTest = z.infer<typeof detectorTestSchema>;

export const scanPolicySchema = z.object({
  id: z.string(),
  name: z.string(),
  enabled: z.boolean(),
  detector_ids: z.array(z.string()),
  scope: z.enum(SCAN_SCOPES),
  collection_ids: z.array(z.string()),
  source_ids: z.array(z.string()),
  action: z.enum(SCAN_ACTIONS),
  min_findings: z.number(),
  min_confidence: z.enum(CONFIDENCES),
  version: z.number(),
});
export type ScanPolicy = z.infer<typeof scanPolicySchema>;
export const scanPolicyListSchema = z.object({
  enforced: z.boolean(),
  items: z.array(scanPolicySchema),
});
export type ScanPolicyList = z.infer<typeof scanPolicyListSchema>;

export const findingSchema = z.object({
  id: z.string(),
  document_id: z.string(),
  document_name: z.string().nullable(),
  document_restricted_from_ai: z.boolean(),
  detector_id: z.string(),
  detector_name: z.string(),
  match_count: z.number(),
  confidence: z.enum(CONFIDENCES),
  locations: z.array(
    z.object({
      page: z.number().nullable(),
      chunk_index: z.number().nullable(),
      count: z.number(),
    }),
  ),
  status: z.enum(FINDING_STATUSES),
  over_shared: z.boolean(),
  last_seen_at: z.string(),
});
export type ContentFinding = z.infer<typeof findingSchema>;
export const findingListSchema = z.object({
  items: z.array(findingSchema),
  next_cursor: z.string().nullable(),
});
export type ContentFindingPage = z.infer<typeof findingListSchema>;

export const rescanSchema = z.object({
  id: z.string(),
  status: z.enum(["queued", "running", "completed", "failed"]),
  documents_total: z.number(),
  documents_scanned: z.number(),
  documents_failed: z.number(),
});
export type Rescan = z.infer<typeof rescanSchema>;

export const scanInsightsSchema = z.object({
  documents_total: z.number(),
  documents_scanned: z.number(),
  documents_restricted: z.number(),
  documents_over_shared: z.number(),
  // Of the last complete scan; null before the first one.
  documents_failed: z.number().nullable(),
  oldest_scan_at: z.string().nullable(),
  last_full_scan_at: z.string().nullable(),
  active_rescan: rescanSchema.nullable(),
  by_detector: z.array(
    z.object({
      detector_id: z.string(),
      name: z.string(),
      findings: z.number(),
      over_shared: z.number(),
    }),
  ),
  by_collection: z.array(
    z.object({
      collection_id: z.string(),
      name: z.string(),
      documents: z.number(),
    }),
  ),
});
export type ScanInsights = z.infer<typeof scanInsightsSchema>;

export const scopeLabelSchema = z.object({
  id: z.string(),
  scope_type: z.string(),
  scope_value: z.string(),
  display_name: z.string(),
  is_active: z.boolean(),
});
export type ScopeLabel = z.infer<typeof scopeLabelSchema>;

export const scopeLabelDetailSchema = scopeLabelSchema.extend({
  collection_count: z.number(),
  external_source_ids: z.array(z.string()),
  metadata_rules: z.array(
    z.object({ field_id: z.string(), match_value: z.string() }),
  ),
});
export type ScopeLabelDetail = z.infer<typeof scopeLabelDetailSchema>;

export const scopeLabelListSchema = z.object({
  items: z.array(scopeLabelSchema),
  next_cursor: z.string().nullable(),
});
export type ScopeLabelPage = z.infer<typeof scopeLabelListSchema>;

export const collectionScopeLabelsSchema = z.object({
  collection_id: z.string(),
  labels: z.array(scopeLabelSchema),
});
export type CollectionScopeLabels = z.infer<typeof collectionScopeLabelsSchema>;
