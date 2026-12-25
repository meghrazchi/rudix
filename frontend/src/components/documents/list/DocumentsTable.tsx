"use client";

import { useState } from "react";
import clsx from "clsx";

import { DocumentsTableRow } from "@/components/documents/list/DocumentsTableRow";
import { DocumentsVirtualRows } from "@/components/documents/list/DocumentsVirtualRowsLazy";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { tableVirtualizeMinRows } from "@/lib/pagination/virtualize";

const HEAD_CLASS = "px-4 py-2.5 text-start font-medium whitespace-nowrap";

/** Documents table header and rows. */
export function DocumentsTable({ ctl }: { ctl: DocumentsPageController }) {
  const {
    tp,
    capabilities,
    setSelectedIds,
    selectableDocumentIds,
    allSelectableSelected,
    documents,
  } = ctl;
  const [scrollElement, setScrollElement] = useState<HTMLDivElement | null>(
    null,
  );
  const virtualize = documents.length > tableVirtualizeMinRows();
  return (
    <div
      ref={setScrollElement}
      className={virtualize ? "max-h-[70vh] overflow-auto" : undefined}
      data-testid={virtualize ? "documents-table-virtual" : undefined}
    >
      <table
        className="w-full border-collapse"
        aria-rowcount={virtualize ? documents.length + 1 : undefined}
      >
        <thead
          className={clsx(
            "border-app-border bg-app-surface border-b",
            virtualize && "sticky top-0 z-10",
          )}
        >
          <tr
            aria-rowindex={virtualize ? 1 : undefined}
            className="text-app-ink-muted text-sm"
          >
            {capabilities.canDelete ? (
              <th scope="col" className="w-10 ps-4 text-start">
                <input
                  type="checkbox"
                  aria-label={tp("selectAll")}
                  checked={allSelectableSelected}
                  disabled={selectableDocumentIds.length === 0}
                  onChange={(event) =>
                    setSelectedIds(
                      new Set(
                        event.target.checked ? selectableDocumentIds : [],
                      ),
                    )
                  }
                  className="accent-app-accent h-4 w-4 align-middle"
                />
              </th>
            ) : null}
            <th scope="col" className={HEAD_CLASS}>
              {tp("tableFilename")}
            </th>
            <th scope="col" className={HEAD_CLASS}>
              {tp("tableStatus")}
            </th>
            <th
              scope="col"
              className={clsx(HEAD_CLASS, "hidden md:table-cell")}
            >
              {tp("tableSource")}
            </th>
            <th
              scope="col"
              className={clsx(HEAD_CLASS, "hidden sm:table-cell")}
            >
              {tp("tableUpdated")}
            </th>
            <th scope="col" className="w-12">
              <span className="sr-only">{tp("tableActions")}</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-app-border divide-y">
          {virtualize ? (
            <DocumentsVirtualRows
              ctl={ctl}
              documents={documents}
              columnCount={capabilities.canDelete ? 6 : 5}
              scrollElement={scrollElement}
            />
          ) : (
            documents.map((document) => (
              <DocumentsTableRow
                key={document.document_id}
                ctl={ctl}
                document={document}
              />
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
