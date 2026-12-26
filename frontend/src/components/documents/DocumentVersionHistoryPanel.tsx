"use client";

import { useQuery } from "@tanstack/react-query";

import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  getDocumentVersions,
  type DocumentVersionResponse,
} from "@/lib/api/documents";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

type DocumentVersionHistoryPanelProps = {
  documentId: string;
};

const CHANGE_REASON_LABELS: Record<string, string> = {
  initial_upload: "Initial upload",
  content_update: "Content update",
  metadata_update: "Metadata update",
  connector_sync: "Connector sync",
  reindex: "Re-indexed",
  tombstone: "Tombstoned",
};

function changeReasonLabel(reason: string): string {
  return CHANGE_REASON_LABELS[reason] ?? reason.replace(/_/g, " ");
}

function changeReasonIcon(reason: string): string {
  if (reason === "initial_upload") return "upload_file";
  if (reason === "content_update") return "edit_document";
  if (reason === "connector_sync") return "sync";
  if (reason === "reindex") return "refresh";
  if (reason === "tombstone") return "delete";
  return "history";
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return "-";
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

function VersionBadge({ isCurrent }: { isCurrent: boolean }) {
  if (!isCurrent) return null;
  return (
    <span className="bg-app-success-soft text-app-success rounded-md px-2 py-0.5 text-xs font-semibold">
      active
    </span>
  );
}

function VersionStatusChip({ status }: { status: string }) {
  const color =
    status === "indexed"
      ? "bg-app-success-soft text-app-success"
      : status === "processing"
        ? "bg-app-subtle text-app-ink"
        : status === "failed"
          ? "bg-app-danger-soft text-app-danger"
          : "bg-app-subtle text-app-ink-muted";
  return (
    <span className={`rounded-md px-2 py-0.5 text-xs font-semibold ${color}`}>
      {status}
    </span>
  );
}

function VersionCard({ version }: { version: DocumentVersionResponse }) {
  return (
    <article
      aria-label={`Version ${version.version_number}`}
      className={`rounded-lg border p-4 ${
        version.is_current
          ? "border-app-accent/30 bg-app-surface"
          : "border-app-border bg-app-surface"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            aria-hidden="true"
            className="material-symbols-outlined text-app-ink-muted text-[18px]"
          >
            {changeReasonIcon(version.change_reason)}
          </span>
          <span className="text-app-ink text-sm font-semibold">
            v{version.version_number}
          </span>
          <VersionBadge isCurrent={version.is_current} />
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <VersionStatusChip status={version.status} />
          <span className="bg-app-accent-soft text-app-accent rounded-md px-2 py-0.5 text-xs font-semibold">
            {changeReasonLabel(version.change_reason)}
          </span>
        </div>
      </div>

      <dl className="mt-3 grid gap-y-1.5 text-xs">
        <div className="flex items-center justify-between gap-3">
          <dt className="text-app-ink-muted">Created</dt>
          <dd className="text-app-ink font-semibold">
            {formatDateTime(version.created_at)}
          </dd>
        </div>

        {version.indexed_at ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Indexed at</dt>
            <dd className="text-app-ink font-semibold">
              {formatDateTime(version.indexed_at)}
            </dd>
          </div>
        ) : null}

        {version.filename ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Filename</dt>
            <dd className="text-app-ink truncate font-semibold">
              {version.filename}
            </dd>
          </div>
        ) : null}

        {version.page_count != null ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Pages</dt>
            <dd className="text-app-ink font-semibold">{version.page_count}</dd>
          </div>
        ) : null}

        {version.chunk_count != null ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Chunks</dt>
            <dd className="text-app-ink font-semibold">
              {version.chunk_count}
            </dd>
          </div>
        ) : null}

        {version.content_hash ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Content hash</dt>
            <dd
              className="text-app-ink-muted font-mono text-xs"
              title={version.content_hash}
            >
              {version.content_hash.slice(0, 12)}&hellip;
            </dd>
          </div>
        ) : null}

        {version.embedding_model ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Embedding model</dt>
            <dd className="text-app-ink font-semibold">
              {version.embedding_model}
            </dd>
          </div>
        ) : null}

        {version.index_version ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Index version</dt>
            <dd className="text-app-ink font-semibold">
              {version.index_version}
            </dd>
          </div>
        ) : null}

        {version.chunking_profile_snapshot?.strategy ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Chunking strategy</dt>
            <dd className="text-app-ink font-semibold">
              {String(version.chunking_profile_snapshot.strategy)}
            </dd>
          </div>
        ) : null}

        {version.source_updated_at ? (
          <div className="flex items-center justify-between gap-3">
            <dt className="text-app-ink-muted">Source updated</dt>
            <dd className="text-app-ink font-semibold">
              {formatDateTime(version.source_updated_at)}
            </dd>
          </div>
        ) : null}
      </dl>
    </article>
  );
}

export function DocumentVersionHistoryPanel({
  documentId,
}: DocumentVersionHistoryPanelProps) {
  const versionsQuery = useQuery({
    queryKey: queryKeys.documents.versions(documentId),
    queryFn: () => getDocumentVersions(documentId),
  });

  if (versionsQuery.isLoading) {
    return (
      <LoadingState
        className="border-app-border text-app-ink-muted border-t pt-5 text-sm"
        title="Loading version history…"
      />
    );
  }

  if (versionsQuery.isError) {
    return (
      <ErrorState
        error={versionsQuery.error}
        description={getApiErrorMessage(versionsQuery.error)}
        onRetry={() => void versionsQuery.refetch()}
      />
    );
  }

  const versions = versionsQuery.data?.items ?? [];

  if (versions.length === 0) {
    return (
      <div className="border-app-border border-t pt-5 text-center">
        <span
          aria-hidden="true"
          className="material-symbols-outlined text-app-ink-subtle text-[32px]"
        >
          history
        </span>
        <p className="text-app-ink-muted mt-2 text-sm">
          No version history yet.
        </p>
        <p className="text-app-ink-muted text-xs">
          Versions are recorded on upload and each re-index.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-app-ink-muted text-xs">
          {versions.length} version{versions.length !== 1 ? "s" : ""} recorded
        </p>
      </div>
      <ol aria-label="Version history" className="space-y-3">
        {versions.map((v) => (
          <li key={v.version_id}>
            <VersionCard version={v} />
          </li>
        ))}
      </ol>
    </div>
  );
}
