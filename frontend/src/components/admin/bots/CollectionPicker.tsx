"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";
import { LoadingState } from "@/components/states/LoadingState";
import {
  listCollections,
  type CollectionListItemResponse,
  type CollectionListResponse,
} from "@/lib/api/collections";
import { queryKeys } from "@/lib/api/query";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";

import { AdminQueryError } from "./AdminQueryError";

const PAGE_SIZE = 20;

type CollectionPickerProps = {
  selectedIds: string[];
  onChange: (ids: string[], names: Record<string, string>) => void;
};

/** Server-searched, paginated collection picker for a channel scope. */
export function CollectionPicker({
  selectedIds,
  onChange,
}: CollectionPickerProps) {
  const t = useTranslations("adminBots.channelScopes");
  const [search, setSearch] = useState("");
  const query = useDebouncedValue(search.trim());
  const list = useInfiniteList<
    CollectionListResponse,
    CollectionListItemResponse
  >({
    queryKey: queryKeys.collections.list({ picker: "bots", query }),
    pageSize: PAGE_SIZE,
    keepPreviousPages: true,
    fetchPage: ({ offset }) =>
      listCollections({
        limit: PAGE_SIZE,
        offset,
        name_query: query || undefined,
      }),
  });

  const toggle = (collection: CollectionListItemResponse, checked: boolean) => {
    const ids = checked
      ? [...selectedIds, collection.collection_id]
      : selectedIds.filter((id) => id !== collection.collection_id);
    onChange(ids, { [collection.collection_id]: collection.name });
  };

  return (
    <div className="space-y-2">
      <PickerSearchInput
        value={search}
        onChange={setSearch}
        placeholder={t("searchCollections")}
        ariaLabel={t("searchCollections")}
      />
      {list.query.isLoading ? (
        <LoadingState compact title={t("loadingCollections")} />
      ) : list.query.isError ? (
        <AdminQueryError
          error={list.query.error}
          onRetry={() => void list.query.refetch()}
        />
      ) : list.items.length === 0 ? (
        <p className="text-sm text-[#68647b]">{t("noCollections")}</p>
      ) : (
        <ul className="max-h-48 space-y-1 overflow-y-auto">
          {list.items.map((collection) => (
            <li key={collection.collection_id}>
              <label className="inline-flex items-center gap-2 text-sm text-[#2a2640]">
                <input
                  type="checkbox"
                  checked={selectedIds.includes(collection.collection_id)}
                  onChange={(event) => toggle(collection, event.target.checked)}
                />
                {collection.name}
              </label>
            </li>
          ))}
        </ul>
      )}
      <LoadMoreFooter
        shown={list.items.length}
        total={list.total}
        hasMore={list.hasMore}
        isLoadingMore={list.isLoadingMore}
        onLoadMore={list.loadMore}
      />
    </div>
  );
}
