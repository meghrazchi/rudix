"use client";

import { useDeferredValue } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";

import { StatusText } from "@/components/documents/StatusText";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { statusTone } from "@/components/documents/list/documents-list-format";
import {
  useRecentQuestions,
  type RecentQuestion,
} from "@/components/pipeline/use-recent-questions";
import { ListTemplate } from "@/components/templates";
import {
  Button,
  DataTable,
  Tabs,
  useUrlPage,
  useUrlState,
  type TableColumn,
} from "@/components/ui";
import {
  listDocuments,
  type DocumentListItemResponse,
} from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";
import { buildPipelineExplorerHref } from "@/lib/pipeline-links";

const PAGE_SIZE = 20;

function DocumentTable() {
  const t = useTranslations("pipeline.start");
  const tDocument = useTranslations("documents.detail");
  const router = useRouter();
  const [search, setSearch] = useUrlState("q", "");
  const [page, setPage] = useUrlPage();
  const params = {
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
    sort_by: "updated_at" as const,
    sort_order: "desc" as const,
    search: useDeferredValue(search.trim()),
  };
  const list = useQuery({
    queryKey: queryKeys.documents.list(params),
    queryFn: () => listDocuments(params),
    placeholderData: keepPreviousData,
  });
  const columns: TableColumn<DocumentListItemResponse>[] = [
    {
      id: "document",
      header: t("document"),
      cell: (row) => (
        <span dir="auto" className="break-words">
          {row.filename}
        </span>
      ),
    },
    {
      id: "status",
      header: t("status"),
      cell: (row) => (
        <StatusText
          label={tDocument(`statuses.${row.status}`)}
          tone={statusTone(row.status)}
        />
      ),
    },
    {
      id: "changed",
      hideOnPhone: true,
      header: t("changed"),
      cell: (row) => <RelativeDate value={row.updated_at} />,
    },
  ];
  return (
    <DataTable
      label={t("documents")}
      columns={columns}
      columnChoice={false}
      rows={list.data?.items ?? []}
      rowId={(row) => row.document_id}
      onRowOpen={(row) =>
        router.push(
          buildPipelineExplorerHref({
            runType: "document.process",
            documentId: row.document_id,
          }),
        )
      }
      search={{
        value: search,
        placeholder: t("searchDocuments"),
        onChange: (value) => {
          setSearch(value);
          setPage(1);
        },
      }}
      paging={{
        kind: "pages",
        page,
        pageSize: PAGE_SIZE,
        total: list.data?.total ?? 0,
        onPageChange: setPage,
      }}
      isLoading={list.isPending}
      error={list.error}
      onRetry={() => void list.refetch()}
      emptyTitle={t("noDocuments")}
      emptyAction={<Button href="/documents">{t("openDocuments")}</Button>}
    />
  );
}

function QuestionTable() {
  const t = useTranslations("pipeline.start");
  const router = useRouter();
  const questions = useRecentQuestions();
  const columns: TableColumn<RecentQuestion>[] = [
    {
      id: "question",
      header: t("question"),
      cell: (row) => (
        <span dir="auto" className="line-clamp-2">
          {row.question}
        </span>
      ),
    },
    {
      id: "asked",
      header: t("asked"),
      cell: (row) => <RelativeDate value={row.askedAt} />,
    },
  ];
  return (
    <DataTable
      label={t("questions")}
      columns={columns}
      columnChoice={false}
      rows={questions.data ?? []}
      rowId={(row) => row.id}
      onRowOpen={(row) =>
        router.push(
          buildPipelineExplorerHref({
            runType: "chat.answer",
            chatMessageId: row.id,
          }),
        )
      }
      isLoading={questions.isPending}
      error={questions.error}
      onRetry={() => void questions.refetch()}
      emptyTitle={t("noQuestions")}
      emptyAction={<Button href="/chat">{t("openChat")}</Button>}
    />
  );
}

/** Starts from something a person knows, never from the number of a run. */
export function PipelineStart() {
  const t = useTranslations("pipeline.start");
  const nav = useTranslations("nav.items.pipeline");
  return (
    <ListTemplate title={nav("label")} description={t("description")}>
      <Tabs
        label={nav("label")}
        tabs={[
          {
            id: "documents",
            label: t("documents"),
            content: <DocumentTable />,
          },
          {
            id: "questions",
            label: t("questions"),
            content: <QuestionTable />,
          },
        ]}
      />
    </ListTemplate>
  );
}
