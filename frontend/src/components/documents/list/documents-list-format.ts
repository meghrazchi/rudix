import type { useTranslations } from "next-intl";

import type { StatusTextTone } from "@/components/documents/StatusText";
import type {
  DocumentDetailResponse,
  DocumentFileType,
  DocumentQualityState,
  DocumentSortBy,
  DocumentStatus,
  DocumentStatusResponse,
  SortOrder,
} from "@/lib/api/documents";

export type DocumentsPageTranslator = ReturnType<
  typeof useTranslations<"documents.page">
>;

const DOCUMENT_PAGE_SIZE = 20;
const CHUNK_PAGE_SIZE = 8;

type StatusFilter = "all" | DocumentStatus;
type FileTypeFilter = "all" | DocumentFileType;
type FreshnessFilter =
  | "all"
  | "current"
  | "trusted"
  | "needs_review"
  | "stale"
  | "expired"
  | "archived";
type QualityFilter = "all" | DocumentQualityState;
type IndexingStatusSummary = {
  total: number;
  uploaded: number;
  indexed: number;
  processing: number;
  failed: number;
};

function parseStatusFilter(value: string | null): StatusFilter {
  if (!value) {
    return "all";
  }
  const supported: DocumentStatus[] = [
    "uploaded",
    "processing",
    "indexed",
    "failed",
    "quarantined",
    "blocked",
    "delete_requested",
    "deleting",
    "deleted",
    "retained_by_policy",
    "pending_scan",
    "infected",
    "extraction_failed",
    "ocr_applied",
    "skipped",
    "unsupported",
  ];
  return supported.includes(value as DocumentStatus)
    ? (value as DocumentStatus)
    : "all";
}

function parseFreshnessFilter(value: string | null): FreshnessFilter {
  if (!value) {
    return "all";
  }
  const supported: FreshnessFilter[] = [
    "current",
    "trusted",
    "needs_review",
    "stale",
    "expired",
    "archived",
  ];
  return supported.includes(value as FreshnessFilter)
    ? (value as FreshnessFilter)
    : "all";
}

function parseQualityFilter(value: string | null): QualityFilter {
  if (!value) {
    return "all";
  }
  const supported: QualityFilter[] = [
    "draft",
    "verified",
    "reviewed",
    "unreviewed",
    "stale",
    "expired",
    "deprecated",
    "archived",
  ];
  return supported.includes(value as QualityFilter)
    ? (value as QualityFilter)
    : "all";
}

function parseSortBy(value: string | null): DocumentSortBy {
  if (value === "updated_at" || value === "filename" || value === "status") {
    return value;
  }
  return "created_at";
}

function parseSortOrder(value: string | null): SortOrder {
  return value === "asc" ? "asc" : "desc";
}

function parseOffset(value: string | null): number {
  if (!value) {
    return 0;
  }
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed) || parsed < 0) {
    return 0;
  }
  return parsed;
}

const DANGER_STATUSES = ["failed", "blocked", "infected", "extraction_failed"];
const WARNING_STATUSES = ["quarantined", "retained_by_policy", "unsupported"];

/** Only problems are coloured; the word says the rest. */
function statusTone(status: string): StatusTextTone {
  if (DANGER_STATUSES.includes(status)) return "danger";
  return WARNING_STATUSES.includes(status) ? "warning" : "neutral";
}

function freshnessTone(status: FreshnessFilter | undefined): StatusTextTone {
  if (status === "expired") return "danger";
  if (status === "needs_review" || status === "stale") return "warning";
  return "neutral";
}

function qualityTone(
  status: DocumentQualityState | null | undefined,
): StatusTextTone {
  if (status === "expired") return "danger";
  if (status === "stale" || status === "deprecated") return "warning";
  return "neutral";
}

function documentSourceLabel(
  sourceProvider: string | null | undefined,
  sourceProviderLabel: string | null | undefined,
  localUploadLabel: string,
): string | null {
  if (sourceProviderLabel) return sourceProviderLabel;
  if (!sourceProvider) return null;
  const map: Record<string, string> = {
    confluence: "Confluence",
    google_drive: "Google Drive",
    "microsoft-sharepoint-onedrive": "SharePoint / OneDrive",
    notion: "Notion",
    jira: "Jira",
    upload: localUploadLabel,
  };
  return map[sourceProvider] ?? sourceProvider.replace(/_/g, " ");
}

function buildPaginationItems(
  currentPage: number,
  totalPages: number,
): Array<number | null> {
  if (totalPages <= 6) {
    return Array.from({ length: totalPages }, (_, index) => index + 1);
  }

  const items: Array<number | null> = [1];
  const left = Math.max(2, currentPage - 1);
  const right = Math.min(totalPages - 1, currentPage + 1);

  if (left > 2) {
    items.push(null);
  }

  for (let page = left; page <= right; page += 1) {
    items.push(page);
  }

  if (right < totalPages - 1) {
    items.push(null);
  }

  items.push(totalPages);
  return items;
}

function deriveDetailStatus(
  detail: DocumentDetailResponse,
  liveStatus: DocumentStatusResponse | undefined,
): DocumentStatus {
  return liveStatus?.status ?? detail.status;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

export {
  freshnessTone,
  qualityTone,
  statusTone,
  CHUNK_PAGE_SIZE,
  DOCUMENT_PAGE_SIZE,
  buildPaginationItems,
  deriveDetailStatus,
  documentSourceLabel,
  parseFreshnessFilter,
  parseOffset,
  parseQualityFilter,
  parseSortBy,
  parseSortOrder,
  parseStatusFilter,
  triggerBlobDownload,
};
export type {
  FileTypeFilter,
  FreshnessFilter,
  IndexingStatusSummary,
  QualityFilter,
  StatusFilter,
};
