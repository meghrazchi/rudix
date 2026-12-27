"use client";

import { useState } from "react";

import { useTranslations } from "next-intl";

import type { CollectionListItemResponse } from "@/lib/api/collections";
import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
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
      <Field label={t("collectionLabel")}>
        <Select
          value={value}
          onChange={(e) => {
            const nextId = e.target.value;
            setPicked(options.find((c) => c.collection_id === nextId) ?? null);
            onChange(nextId);
          }}
          disabled={disabled}
        >
          <option value="">{t("collectionNone")}</option>
          {options.map((c) => (
            <option key={c.collection_id} value={c.collection_id}>
              {c.name}
            </option>
          ))}
        </Select>
      </Field>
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
