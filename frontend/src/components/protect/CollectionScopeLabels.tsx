"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  MutationError,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import {
  getCollectionScopeLabels,
  listScopeLabels,
  setCollectionScopeLabels,
} from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import type {
  ScopeLabel,
  ScopeLabelPage,
} from "@/lib/schemas/content-protection";

const PAGE_SIZE = 50;

function LabelPicker({
  collectionId,
  current,
  onDone,
}: {
  collectionId: string;
  current: ScopeLabel[];
  onDone: () => void;
}) {
  const t = useTranslations("protect.scopes");
  const common = useTranslations("common");
  const queryClient = useQueryClient();
  const [chosen, setChosen] = useState(() => current.map((label) => label.id));
  const list = useInfiniteList<ScopeLabelPage, ScopeLabel>({
    queryKey: protectKeys.scopeLabels,
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) => listScopeLabels({ cursor, limit: PAGE_SIZE }),
  });
  const save = useMutation({
    mutationFn: (labelIds: string[]) =>
      setCollectionScopeLabels(collectionId, labelIds),
    onSuccess: (saved) => {
      queryClient.setQueryData(
        protectKeys.collectionLabels(collectionId),
        saved,
      );
      onDone();
    },
  });
  // Labels of this collection first, also when they are on a later page.
  const known = new Set(current.map((label) => label.id));
  const labels = [
    ...current,
    ...list.items.filter((label) => label.is_active && !known.has(label.id)),
  ];
  return (
    <div className="space-y-2">
      <QueryView query={list.query}>
        {() => (
          <>
            {labels.map((label) => (
              <label key={label.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={chosen.includes(label.id)}
                  onChange={(event) =>
                    setChosen(
                      event.target.checked
                        ? [...chosen, label.id]
                        : chosen.filter((id) => id !== label.id),
                    )
                  }
                />
                {label.display_name} ({label.scope_type})
              </label>
            ))}
            {labels.length === 0 ? (
              <p className="text-sm">{t("emptyTitle")}</p>
            ) : null}
            <LoadMoreFooter
              shown={list.items.length}
              total={null}
              hasMore={list.hasMore}
              isLoadingMore={list.isLoadingMore}
              onLoadMore={list.loadMore}
            />
          </>
        )}
      </QueryView>
      <MutationError error={save.error} />
      <div className="flex gap-2">
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={save.isPending}
          onClick={() => save.mutate(chosen)}
        >
          {common("save")}
        </button>
        <button type="button" className={SECONDARY_BUTTON} onClick={onDone}>
          {common("cancel")}
        </button>
      </div>
    </div>
  );
}

/** The scope labels of one collection, in the collection drawer. */
export default function CollectionScopeLabels({
  collectionId,
  canManage,
}: {
  collectionId: string;
  canManage: boolean;
}) {
  const t = useTranslations("protect.scopes");
  const common = useTranslations("common");
  const [editing, setEditing] = useState(false);
  const query = useQuery({
    queryKey: protectKeys.collectionLabels(collectionId),
    queryFn: () => getCollectionScopeLabels(collectionId),
  });
  return (
    <section className="space-y-2">
      <h5 className="text-app-ink-subtle text-[11px] font-semibold tracking-wider uppercase">
        {t("title")}
      </h5>
      <p className="text-app-ink-subtle text-xs">{t("collectionHint")}</p>
      <QueryView query={query}>
        {({ labels }) =>
          editing ? (
            <LabelPicker
              collectionId={collectionId}
              current={labels}
              onDone={() => setEditing(false)}
            />
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="min-w-0 break-words">
                {labels.length > 0
                  ? labels.map((label) => label.display_name).join(", ")
                  : t("none")}
              </span>
              {canManage ? (
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  onClick={() => setEditing(true)}
                >
                  {common("edit")}
                </button>
              ) : null}
            </div>
          )
        }
      </QueryView>
    </section>
  );
}
