"use client";

import type { ReactNode } from "react";

import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModal";
import { CitationEvidenceCallout } from "@/components/documents/detail/CitationEvidenceCallout";
import { DocumentDetailActions } from "@/components/documents/detail/DocumentDetailActions";
import { DocumentDetailTabs } from "@/components/documents/detail/DocumentDetailTabs";
import { useDocumentDetail } from "@/components/documents/detail/useDocumentDetail";
import {
  graphTone,
  statusTone,
} from "@/components/documents/detail/detail-format";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { getApiErrorMessage } from "@/lib/api/errors";

type DocumentDetailPageProps = {
  documentId: string;
};

const WARN_FRESHNESS = ["stale", "expired", "needs_review", "archived"];

export function DocumentDetailPage({ documentId }: DocumentDetailPageProps) {
  const ctl = useDocumentDetail(documentId);
  const { td, detailQuery, detail, currentStatus, graphStatus } = ctl;
  const back = { href: ctl.safeBackHref, label: td("back") };

  if (!detail || !currentStatus || ctl.notFoundOrInaccessible) {
    let state: ReactNode = null;
    if (ctl.notFoundOrInaccessible) {
      state = (
        <EmptyState
          title={td("notFoundTitle")}
          description={td("notFoundDesc")}
        />
      );
    } else if (detailQuery.isError) {
      state = (
        <ErrorState
          error={detailQuery.error}
          description={getApiErrorMessage(detailQuery.error)}
          onRetry={() => {
            void detailQuery.refetch();
            void ctl.statusQuery.refetch();
          }}
        />
      );
    } else if (detailQuery.isLoading) {
      state = <LoadingState title={td("loading")} />;
    }
    return (
      <DetailTemplate title={td("title")} back={back}>
        {state}
      </DetailTemplate>
    );
  }

  return (
    <DetailTemplate
      title={detail.filename}
      back={back}
      actions={<DocumentDetailActions ctl={ctl} detail={detail} />}
      facts={[
        {
          label: td("statusLabel"),
          value: (
            <StatusText
              label={td(`statuses.${currentStatus}`)}
              tone={statusTone(currentStatus)}
            />
          ),
        },
        ...(graphStatus && graphTone(graphStatus) !== "neutral"
          ? [
              {
                label: td("lifecycle.graphExtraction"),
                value: (
                  <StatusText
                    label={td(`graphStatuses.${graphStatus}`)}
                    tone={graphTone(graphStatus)}
                  />
                ),
              },
            ]
          : []),
        { label: td("fileType"), value: detail.file_type.toUpperCase() },
        { label: td("pageCount"), value: detail.page_count ?? "-" },
        { label: td("chunkCount"), value: detail.chunk_count },
        {
          label: td("updatedMetric"),
          value: <RelativeDate value={detail.updated_at} />,
        },
      ]}
    >
      {ctl.actionFeedback ? (
        <p role="status" className="text-app-ink text-sm">
          {ctl.actionFeedback}
          {ctl.actionRequestId
            ? ` (${td("traceId")}: ${ctl.actionRequestId})`
            : ""}
        </p>
      ) : null}
      {td.has(`statusHelp.${currentStatus}`) ? (
        <p className="text-app-ink-muted max-w-3xl text-sm">
          {td(`statusHelp.${currentStatus}`)}
        </p>
      ) : null}
      {detail.review_status && WARN_FRESHNESS.includes(detail.review_status) ? (
        <p className="border-app-warning text-app-ink max-w-3xl border-s-2 ps-3 text-sm">
          {td("freshnessWarning", {
            status: td(`freshnessStatuses.${detail.review_status}`),
          })}
        </p>
      ) : null}
      <CitationEvidenceCallout ctl={ctl} detail={detail} />
      <DocumentDetailTabs ctl={ctl} detail={detail} />
      {ctl.previewCitationSet ? (
        <CitationPreviewDrawer
          citations={ctl.previewCitationSet.citations}
          initialIndex={ctl.previewCitationSet.initialIndex}
          onClose={() => ctl.setPreviewCitationSet(null)}
        />
      ) : null}
    </DetailTemplate>
  );
}
