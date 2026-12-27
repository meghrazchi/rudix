"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { Section } from "@/components/admin/insights/Section";
import { Button, DataTable } from "@/components/ui";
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
  // An id, "new", or nothing open.
  const [editing, setEditing] = useState<string | null>(null);
  const list = useInfiniteList<ScopeLabelPage, ScopeLabel>({
    queryKey: protectKeys.scopeLabels,
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) => listScopeLabels({ cursor, limit: PAGE_SIZE }),
  });
  return (
    <Section
      title={t("scopes.title")}
      description={t("scopes.description")}
      actions={
        canManage ? (
          <Button onClick={() => setEditing("new")}>
            {t("scopes.create")}
          </Button>
        ) : null
      }
    >
      <DataTable
        label={t("scopes.title")}
        columns={[
          {
            id: "name",
            header: t("common.name"),
            cell: (label) => (
              <span className="break-words">{label.display_name}</span>
            ),
          },
          {
            id: "type",
            header: t("scopes.type"),
            cell: (label) => label.scope_type,
          },
          {
            id: "value",
            hideOnPhone: true,
            header: t("scopes.value"),
            cell: (label) => label.scope_value,
          },
          {
            id: "status",
            header: t("issues.status"),
            cell: (label) => t(label.is_active ? "common.on" : "common.off"),
          },
        ]}
        columnChoice={false}
        rows={list.items}
        rowId={(label) => label.id}
        onRowOpen={canManage ? (label) => setEditing(label.id) : undefined}
        paging={{
          kind: "more",
          shown: list.items.length,
          hasMore: list.hasMore,
          isLoadingMore: list.isLoadingMore,
          onLoadMore: list.loadMore,
        }}
        isLoading={list.query.isPending}
        error={list.query.data ? null : list.query.error}
        onRetry={() => void list.query.refetch()}
        emptyTitle={t("scopes.emptyTitle")}
        emptyDescription={t("scopes.emptyDescription")}
      />
      {editing ? (
        <ScopeLabelDialog
          labelId={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  );
}
