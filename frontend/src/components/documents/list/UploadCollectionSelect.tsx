"use client";

import { useState } from "react";

import { useTranslations } from "next-intl";

import type { CollectionListItemResponse } from "@/lib/api/collections";
import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";

/**
 * Collection select of the upload modal. With `collectionSearch` it searches
 * collections by name on the server and pages with "Load more".
 */
export function UploadCollectionSelect({
  collections,
  collectionSearch,
  value,
  onChange,
  disabled,
}: {
  collections: CollectionListItemResponse[];
  collectionSearch?: CollectionSearchList;
  value: string;
  onChange: (collectionId: string) => void;
  disabled: boolean;
}) {
  const t = useTranslations("documents.uploadModal");
  const tc = useTranslations("collections.page");
  const tCommon = useTranslations("common");
  // The picked collection stays an option when a later search or page no
  // longer returns it, so the select never shows "None" while the upload
  // would still go into the hidden collection.
  const [picked, setPicked] = useState<CollectionListItemResponse | null>(null);
  const searching = Boolean(collectionSearch?.search.trim());
  const options =
    value &&
    picked?.collection_id === value &&
    !collections.some((c) => c.collection_id === value)
      ? [picked, ...collections]
      : collections;

  if (collections.length === 0 && !searching) {
    return null;
  }

  return (
    <div className="sm:col-span-2">
      <label className="text-app-ink-muted mb-1 block text-xs font-semibold">
        {t("collectionLabel")}
      </label>
      {collectionSearch ? (
        <PickerSearchInput
          className="mb-2"
          value={collectionSearch.search}
          onChange={collectionSearch.setSearch}
          placeholder={tc("filterPlaceholder")}
          ariaLabel={`${tCommon("search")}: ${t("collectionLabel")}`}
          disabled={disabled}
        />
      ) : null}
      <select
        value={value}
        onChange={(e) => {
          const nextId = e.target.value;
          setPicked(options.find((c) => c.collection_id === nextId) ?? null);
          onChange(nextId);
        }}
        className="border-app-border-control bg-app-surface text-app-ink focus:ring-app-accent/20 w-full rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
        disabled={disabled}
      >
        <option value="">{t("collectionNone")}</option>
        {options.map((c) => (
          <option key={c.collection_id} value={c.collection_id}>
            {c.name}
          </option>
        ))}
      </select>
      {collectionSearch ? (
        <LoadMoreFooter
          shown={collections.length}
          total={collectionSearch.total}
          hasMore={collectionSearch.hasMore}
          isLoadingMore={collectionSearch.isLoadingMore}
          onLoadMore={collectionSearch.loadMore}
          searchHint
        />
      ) : null}
    </div>
  );
}
