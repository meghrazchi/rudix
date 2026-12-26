"use client";

import { FileText } from "lucide-react";
import Link from "next/link";

import {
  documentSourceLabel,
  freshnessTone,
  qualityTone,
  statusTone,
} from "@/components/documents/list/documents-list-format";
import {
  DocumentRowMenu,
  documentHref,
} from "@/components/documents/list/DocumentRowMenu";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import type { DocumentListResponse } from "@/lib/api/documents";
import { canDeleteDocument } from "@/lib/documents-ui";

type Option = { value: string; label: string };

function labelOf(
  options: readonly Option[],
  value: string | null | undefined,
): string {
  return (
    options.find((option) => option.value === value)?.label ?? String(value)
  );
}

/** One documents table row: name first, state, source, date and its menu. */
export function DocumentsTableRow({
  ctl,
  document,
  ariaRowIndex,
  virtualIndex,
  measureRef,
}: {
  ctl: DocumentsPageController;
  document: DocumentListResponse["items"][number];
  /** 1-based row position including the header row. */
  ariaRowIndex?: number;
  /** Set when the row is rendered by the virtualiser. */
  virtualIndex?: number;
  measureRef?: (element: Element | null) => void;
}) {
  const { tp, capabilities, selectedIds, setSelectedIds } = ctl;
  const id = document.document_id;
  const freshness = freshnessTone(document.review_status);
  const quality = qualityTone(document.quality_state);
  const groups = [
    ...(document.collections ?? []).map((collection) => collection.name),
    ...(document.tags ?? []).map((tag) => `#${tag}`),
  ];

  return (
    <tr
      ref={measureRef}
      aria-rowindex={ariaRowIndex}
      data-index={virtualIndex}
      className="hover:bg-app-subtle align-top"
    >
      {capabilities.canDelete ? (
        <td className="w-10 py-3 ps-4">
          <input
            type="checkbox"
            aria-label={tp("selectDocument", { filename: document.filename })}
            checked={selectedIds.has(id)}
            disabled={!canDeleteDocument(document.status)}
            onChange={(event) => {
              const { checked } = event.target;
              setSelectedIds((previous) => {
                const next = new Set(previous);
                if (checked) next.add(id);
                else next.delete(id);
                return next;
              });
            }}
            className="accent-app-accent mt-0.5 h-4 w-4 disabled:opacity-40"
          />
        </td>
      ) : null}
      <td className="w-full max-w-0 px-4 py-3">
        <div className="flex min-w-0 items-start gap-2.5">
          <FileText
            aria-hidden="true"
            className="text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0"
          />
          <div className="min-w-0">
            <Link
              href={documentHref(id, ctl.currentListHref)}
              title={document.filename}
              dir="auto"
              className="app-focus text-app-ink block truncate rounded text-start text-sm font-medium hover:underline"
            >
              {document.filename}
            </Link>
            {groups.length > 0 ? (
              <p
                dir="auto"
                className="text-app-ink-muted mt-0.5 truncate text-start text-xs"
              >
                {groups.join(", ")}
              </p>
            ) : null}
            {document.error_message ? (
              <p className="text-app-danger mt-0.5 text-xs">
                {document.error_message}
              </p>
            ) : null}
          </div>
        </div>
      </td>
      <td className="px-4 py-3">
        <div className="flex flex-col items-start gap-0.5 whitespace-nowrap">
          <StatusText
            label={labelOf(ctl.statusFilterOptions, document.status)}
            tone={statusTone(document.status)}
          />
          {freshness !== "neutral" ? (
            <StatusText
              label={labelOf(
                ctl.freshnessFilterOptions,
                document.review_status,
              )}
              tone={freshness}
            />
          ) : null}
          {quality !== "neutral" &&
          document.quality_state !== document.review_status ? (
            <StatusText
              label={labelOf(ctl.qualityFilterOptions, document.quality_state)}
              tone={quality}
            />
          ) : null}
        </div>
      </td>
      <td className="text-app-ink-muted hidden px-4 py-3 text-sm whitespace-nowrap md:table-cell">
        {documentSourceLabel(
          document.source_provider ?? document.source,
          document.source_provider_label,
          tp("localUpload"),
        ) ?? tp("localUpload")}
      </td>
      <td className="text-app-ink-muted hidden px-4 py-3 text-sm sm:table-cell">
        <RelativeDate value={document.updated_at} />
      </td>
      <td className="py-2 pe-3">
        <DocumentRowMenu ctl={ctl} document={document} />
      </td>
    </tr>
  );
}
