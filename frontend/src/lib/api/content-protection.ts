import { apiRequest } from "@/lib/api/request";
import {
  collectionScopeLabelsSchema,
  contentDetectorListSchema,
  contentDetectorSchema,
  detectorTestSchema,
  findingListSchema,
  findingSchema,
  rescanSchema,
  scanInsightsSchema,
  scanPolicyListSchema,
  scanPolicySchema,
  scopeLabelDetailSchema,
  scopeLabelListSchema,
  type CollectionScopeLabels,
  type Confidence,
  type ContentDetector,
  type ContentFinding,
  type ContentFindingPage,
  type DetectorTest,
  type FindingStatus,
  type Rescan,
  type ScanInsights,
  type ScanPolicy,
  type ScanPolicyList,
  type ScopeLabelDetail,
  type ScopeLabelPage,
} from "@/lib/schemas/content-protection";
import type {
  DetectorBody,
  ScanPolicyBody,
  ScopeLabelBody,
} from "@/lib/schemas/protect-forms";

// Content detectors, data scans, and scope labels (1.9.0, R19-10).

const DETECTORS = "/content-detectors";
const SCAN = "/data-scan";
const SCOPES = "/data-scopes";
const id = encodeURIComponent;

export async function listContentDetectors(): Promise<ContentDetector[]> {
  return contentDetectorListSchema.parse(await apiRequest<unknown>(DETECTORS))
    .items;
}

export async function saveContentDetector(
  existing: ContentDetector | null,
  { kind, ...body }: DetectorBody,
): Promise<ContentDetector> {
  return contentDetectorSchema.parse(
    await apiRequest<unknown>(
      existing ? `${DETECTORS}/${id(existing.id)}` : DETECTORS,
      {
        method: existing ? "PUT" : "POST",
        json: existing
          ? { ...body, version: existing.version }
          : { ...body, kind },
      },
    ),
  );
}

/** The text goes out once; it is not cached, retried, or stored. */
export async function testContentDetector(
  detectorId: string,
  text: string,
): Promise<DetectorTest> {
  return detectorTestSchema.parse(
    await apiRequest<unknown>(`${DETECTORS}/${id(detectorId)}/test`, {
      method: "POST",
      json: { text },
      retry: false,
    }),
  );
}

export async function listScanPolicies(): Promise<ScanPolicyList> {
  return scanPolicyListSchema.parse(
    await apiRequest<unknown>(`${SCAN}/policies`),
  );
}

export async function saveScanPolicy(
  existing: ScanPolicy | null,
  body: ScanPolicyBody,
): Promise<ScanPolicy> {
  return scanPolicySchema.parse(
    await apiRequest<unknown>(
      existing ? `${SCAN}/policies/${id(existing.id)}` : `${SCAN}/policies`,
      {
        method: existing ? "PUT" : "POST",
        json: existing ? { ...body, version: existing.version } : body,
      },
    ),
  );
}

export type FindingFilters = {
  status?: FindingStatus;
  detector_id?: string;
  confidence?: Confidence;
  over_shared?: boolean;
};

export async function listFindings(
  filters: FindingFilters,
  page: { cursor?: string; limit: number },
): Promise<ContentFindingPage> {
  return findingListSchema.parse(
    await apiRequest<unknown>(`${SCAN}/findings`, {
      query: { ...filters, ...page },
    }),
  );
}

export async function reviewFinding(
  findingId: string,
  status: "open" | "accepted",
): Promise<ContentFinding> {
  return findingSchema.parse(
    await apiRequest<unknown>(`${SCAN}/findings/${id(findingId)}`, {
      method: "PATCH",
      json: { status },
    }),
  );
}

export async function getScanInsights(): Promise<ScanInsights> {
  return scanInsightsSchema.parse(
    await apiRequest<unknown>(`${SCAN}/insights`),
  );
}

/** The same key returns the same run, so a repeated click starts one scan. */
export async function startRescan(idempotencyKey: string): Promise<Rescan> {
  return rescanSchema.parse(
    await apiRequest<unknown>(`${SCAN}/rescan`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  );
}

export async function listScopeLabels(page: {
  cursor?: string;
  limit: number;
}): Promise<ScopeLabelPage> {
  return scopeLabelListSchema.parse(
    await apiRequest<unknown>(SCOPES, { query: page }),
  );
}

export async function getScopeLabel(
  labelId: string,
): Promise<ScopeLabelDetail> {
  return scopeLabelDetailSchema.parse(
    await apiRequest<unknown>(`${SCOPES}/${id(labelId)}`),
  );
}

export async function createScopeLabel(
  body: ScopeLabelBody,
): Promise<ScopeLabelDetail> {
  return scopeLabelDetailSchema.parse(
    await apiRequest<unknown>(SCOPES, { method: "POST", json: body }),
  );
}

/** A connector source list that is left out keeps the stored one. */
export async function updateScopeLabel(
  labelId: string,
  body: Pick<ScopeLabelBody, "display_name" | "metadata_rules"> & {
    is_active: boolean;
  },
): Promise<ScopeLabelDetail> {
  return scopeLabelDetailSchema.parse(
    await apiRequest<unknown>(`${SCOPES}/${id(labelId)}`, {
      method: "PUT",
      json: body,
    }),
  );
}

export async function getCollectionScopeLabels(
  collectionId: string,
): Promise<CollectionScopeLabels> {
  return collectionScopeLabelsSchema.parse(
    await apiRequest<unknown>(`/collections/${id(collectionId)}/scope-labels`),
  );
}

export async function setCollectionScopeLabels(
  collectionId: string,
  labelIds: string[],
): Promise<CollectionScopeLabels> {
  return collectionScopeLabelsSchema.parse(
    await apiRequest<unknown>(`/collections/${id(collectionId)}/scope-labels`, {
      method: "PUT",
      json: { label_ids: labelIds },
    }),
  );
}
