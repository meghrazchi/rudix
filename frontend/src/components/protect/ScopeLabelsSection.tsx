"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import type { InfiniteData } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  Badge,
  Card,
  PRIMARY_BUTTON,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { EmptyState } from "@/components/states/EmptyState";
import { listScopeLabels } from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import type {
  ScopeLabel,
  ScopeLabelPage,
} from "@/lib/schemas/content-protection";

const ScopeLabelDialog = dynamic(() =>
  import("@/components/protect/ScopeLabelDialog").then(
    (m) => m.ScopeLabelDialog,
  ),
);

const PAGE_SIZE = 50;

/** Whose data is whose: the labels that cross-scope detection compares. */
export function ScopeLabelsSection({ canManage }: { canManage: boolean }) {
  const t = useTranslations("protect");
  const common = useTranslations("common");
  // An id, "new", or nothing open.
  const [editing, setEditing] = useState<string | null>(null);
  const list = useInfiniteList<ScopeLabelPage, ScopeLabel>({
    queryKey: protectKeys.scopeLabels,
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) => listScopeLabels({ cursor, limit: PAGE_SIZE }),
  });
  return (
    <Card
      title={t("scopes.title")}
      description={t("scopes.description")}
      action={
        canManage ? (
          <button
            type="button"
            className={PRIMARY_BUTTON}
            onClick={() => setEditing("new")}
          >
            {t("scopes.create")}
          </button>
        ) : null
      }
    >
      <QueryView<InfiniteData<ScopeLabelPage>> query={list.query}>
        {({ pages }) =>
          pages[0].items.length === 0 ? (
            <EmptyState
              title={t("scopes.emptyTitle")}
              description={t("scopes.emptyDescription")}
            />
          ) : (
            <>
              <ul className="divide-app-border divide-y">
                {list.items.map((label) => (
                  <li
                    key={label.id}
                    className="flex flex-wrap items-center justify-between gap-3 py-3"
                  >
                    <div className="min-w-0">
                      <p className="font-semibold break-words">
                        {label.display_name}
                      </p>
                      <p className="text-app-ink-muted text-sm break-words">
                        {label.scope_type}: {label.scope_value}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      {label.is_active ? null : (
                        <Badge>{t("common.off")}</Badge>
                      )}
                      {canManage ? (
                        <button
                          type="button"
                          className={SECONDARY_BUTTON}
                          aria-label={t("common.editNamed", {
                            name: label.display_name,
                          })}
                          onClick={() => setEditing(label.id)}
                        >
                          {common("edit")}
                        </button>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
              <LoadMoreFooter
                shown={list.items.length}
                total={null}
                hasMore={list.hasMore}
                isLoadingMore={list.isLoadingMore}
                onLoadMore={list.loadMore}
              />
            </>
          )
        }
      </QueryView>
      {editing ? (
        <ScopeLabelDialog
          labelId={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Card>
  );
}
