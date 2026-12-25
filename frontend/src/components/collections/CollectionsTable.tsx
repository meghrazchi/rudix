"use client";

import clsx from "clsx";
import { Folder } from "lucide-react";

import { accessPolicyLabel } from "@/components/collections/collection-format";
import { CollectionRowMenu } from "@/components/collections/CollectionRowMenu";
import type { CollectionsPageController } from "@/components/collections/useCollectionsPage";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import type { CollectionListItemResponse } from "@/lib/api/collections";

const HEAD_CLASS = "px-4 py-2.5 text-start font-medium whitespace-nowrap";
const CELL_CLASS = "text-app-ink-muted px-4 py-3 text-sm";

function CollectionRow({
  ctl,
  collection,
}: {
  ctl: CollectionsPageController;
  collection: CollectionListItemResponse;
}) {
  const { tc } = ctl;
  const { document_count: total, indexed_count: indexed } = collection;
  const note = collection.is_dynamic ? tc("dynamicLabel") : null;
  const detail = [note, collection.description].filter(Boolean).join(" · ");
  return (
    <tr className="hover:bg-app-subtle align-top">
      <td className="w-full max-w-0 px-4 py-3">
        <div className="flex min-w-0 items-start gap-2.5">
          <Folder
            aria-hidden="true"
            className="text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0"
          />
          <div className="min-w-0">
            <button
              type="button"
              dir="auto"
              title={collection.name}
              onClick={() =>
                ctl.setSelectedCollectionId(collection.collection_id)
              }
              className="app-focus text-app-ink block max-w-full truncate rounded text-start text-sm font-medium hover:underline"
            >
              {collection.name}
            </button>
            {detail ? (
              <p
                dir="auto"
                className="text-app-ink-muted mt-0.5 truncate text-start text-xs"
              >
                {detail}
              </p>
            ) : null}
          </div>
        </div>
      </td>
      <td className={clsx(CELL_CLASS, "whitespace-nowrap")}>
        {indexed < total
          ? tc("docsIndexedOf", { indexed, total })
          : total.toLocaleString()}
      </td>
      <td
        className={clsx(CELL_CLASS, "hidden whitespace-nowrap md:table-cell")}
      >
        {accessPolicyLabel(collection.access_policy, tc)}
      </td>
      <td className={clsx(CELL_CLASS, "hidden max-w-56 lg:table-cell")}>
        <span dir="auto" className="block truncate text-start">
          {collection.owner_email ?? collection.owner_id}
        </span>
      </td>
      <td className={clsx(CELL_CLASS, "hidden sm:table-cell")}>
        <RelativeDate value={collection.updated_at} />
      </td>
      <td className="py-2 pe-3">
        <CollectionRowMenu ctl={ctl} collection={collection} />
      </td>
    </tr>
  );
}

/** Collections by name, with their size, access and last change. */
export function CollectionsTable({ ctl }: { ctl: CollectionsPageController }) {
  const { tc, collectionsList } = ctl;
  return (
    <div className="border-app-border rounded-lg border">
      <table className="w-full border-collapse">
        <thead className="border-app-border border-b">
          <tr className="text-app-ink-muted text-sm">
            <th scope="col" className={HEAD_CLASS}>
              {tc("tableName")}
            </th>
            <th scope="col" className={HEAD_CLASS}>
              {tc("tableDocuments")}
            </th>
            <th
              scope="col"
              className={clsx(HEAD_CLASS, "hidden md:table-cell")}
            >
              {tc("tableAccess")}
            </th>
            <th
              scope="col"
              className={clsx(HEAD_CLASS, "hidden lg:table-cell")}
            >
              {tc("ownerLabel")}
            </th>
            <th
              scope="col"
              className={clsx(HEAD_CLASS, "hidden sm:table-cell")}
            >
              {tc("tableUpdated")}
            </th>
            <th scope="col" className="w-12">
              <span className="sr-only">{tc("tableActions")}</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-app-border divide-y">
          {ctl.visibleCollections.map((collection) => (
            <CollectionRow
              key={collection.collection_id}
              ctl={ctl}
              collection={collection}
            />
          ))}
        </tbody>
      </table>
      <LoadMoreFooter
        shown={ctl.allCollections.length}
        total={collectionsList.total}
        hasMore={collectionsList.hasMore}
        isLoadingMore={collectionsList.isLoadingMore}
        onLoadMore={collectionsList.loadMore}
        className="border-app-border text-app-ink-muted flex flex-wrap items-center justify-between gap-3 border-t px-4 py-3 text-sm"
      />
    </div>
  );
}
