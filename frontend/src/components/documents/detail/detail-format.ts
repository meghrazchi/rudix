import type { StatusTextTone } from "@/components/documents/StatusText";
import type { DocumentStatus } from "@/lib/api/documents";

import type { TimelineStepState } from "@/components/documents/detail/detail-lifecycle";

const CHUNK_PAGE_SIZE = 8;
const CHUNK_PREVIEW_MAX_CHARS = 420;

function formatDate(value: string | null | undefined): string {
  if (!value) {
    return "-";
  }
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

function truncateChunkPreview(value: string): string {
  if (value.length <= CHUNK_PREVIEW_MAX_CHARS) {
    return value;
  }
  return `${value.slice(0, CHUNK_PREVIEW_MAX_CHARS).trimEnd()}…`;
}

type NoChunksMessages = {
  processing: string;
  failed: string;
  deleting: string;
  default: string;
};

function noChunksMessage(
  status: DocumentStatus,
  messages: NoChunksMessages,
): string {
  if (status === "processing" || status === "uploaded") {
    return messages.processing;
  }
  if (status === "failed") {
    return messages.failed;
  }
  if (status === "deleting" || status === "deleted") {
    return messages.deleting;
  }
  return messages.default;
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

function graphTone(status: string): StatusTextTone {
  return status === "failed" ? "danger" : "neutral";
}

function timelineStepClass(state: TimelineStepState): string {
  if (state === "completed") {
    return "border-app-accent bg-app-accent text-app-on-accent";
  }
  if (state === "active") {
    return "border-app-accent bg-app-surface text-app-accent";
  }
  if (state === "failed") {
    return "border-app-danger/25 bg-app-danger-soft text-app-danger";
  }
  return "border-app-border bg-app-surface text-app-ink-muted";
}

function timelineStepGlyph(state: TimelineStepState): string {
  if (state === "failed") {
    return "!";
  }
  if (state === "pending") {
    return "·";
  }
  return "✓";
}

export {
  CHUNK_PAGE_SIZE,
  formatDate,
  graphTone,
  noChunksMessage,
  timelineStepClass,
  timelineStepGlyph,
  triggerBlobDownload,
  truncateChunkPreview,
};
export {
  qualityTone,
  statusTone,
} from "@/components/documents/list/documents-list-format";
export type { NoChunksMessages };
