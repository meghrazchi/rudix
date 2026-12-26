"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  listCollections,
  type CollectionListItemResponse,
  type CollectionListResponse,
} from "@/lib/api/collections";
import { queryKeys } from "@/lib/api/query";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";

const PAGE_SIZE = 20;

/** Chooses collections from a list that is searched on the server. */
export function CollectionPicker({
  selectedIds,
  onChange,
}: {
  selectedIds: string[];
  onChange: (ids: string[]) => void;
}) {
  const t = useTranslations("adminBots.collections");
  const [search, setSearch] = useState("");
  const query = useDebouncedValue(search.trim());
  const list = useInfiniteList<
    CollectionListResponse,
    CollectionListItemResponse
  >({
    queryKey: queryKeys.collections.list({ picker: "bots", query }),
    pageSize: PAGE_SIZE,
    keepPreviousPages: true,
    retry: (count) => count < 1,
    fetchPage: ({ offset }) =>
      listCollections({
        limit: PAGE_SIZE,
        offset,
        search: query || undefined,
      }),
  });
  return (
    <div className="space-y-3">
      <Field label={t("search")} hideLabel>
        <Input
          type="search"
          placeholder={t("search")}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </Field>
      <SectionState
        isLoading={list.query.isLoading}
        error={list.query.error}
        onRetry={() => void list.query.refetch()}
      >
        {list.items.length === 0 ? (
          <p className="text-app-ink-subtle text-sm">{t("empty")}</p>
        ) : (
          <ul className="max-h-48 space-y-2 overflow-y-auto p-1">
            {list.items.map(({ collection_id: id, name }) => (
              <li key={id}>
                <Checkbox
                  label={name}
                  checked={selectedIds.includes(id)}
                  onChange={(event) =>
                    onChange(
                      event.target.checked
                        ? [...selectedIds, id]
                        : selectedIds.filter((item) => item !== id),
                    )
                  }
                />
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
      </SectionState>
    </div>
  );
}
