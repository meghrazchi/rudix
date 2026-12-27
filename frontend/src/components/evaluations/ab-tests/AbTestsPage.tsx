"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import {
  readPage,
  useUrlState,
} from "@/components/evaluations/shared/use-url-state";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import {
  listAbExperiments,
  type AbExperimentResponse,
} from "@/lib/api/ab-testing";
import { queryKeys } from "@/lib/api/query";

const NewTestDialog = dynamic(
  () =>
    import("@/components/evaluations/ab-tests/NewTestDialog").then(
      (module) => module.NewTestDialog,
    ),
  { ssr: false },
);

const PAGE_SIZE = 25;
const testHref = (id: string) => `/evaluations/ab-tests/${id}`;

/** Tests of two or more setups on the same questions. */
export function AbTestsPage() {
  const t = useTranslations("evaluations.abTests");
  const router = useRouter();
  const { canManage } = useEvaluationAccess();
  const { read, write } = useUrlState();
  const [creating, setCreating] = useState(false);
  const page = readPage(read("page"));
  const params = { limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE };
  const sets = useQuestionSets();
  const tests = useQuery({
    queryKey: queryKeys.evaluations.abTests(params),
    queryFn: () => listAbExperiments(params),
  });
  const total = tests.data?.total ?? 0;
  const setName = (id: string) =>
    sets.data?.items.find((set) => set.evaluation_set_id === id)?.name ?? "-";
  return (
    <ListTemplate
      title={t("title")}
      description={t("description")}
      actions={
        canManage ? (
          <Button variant="primary" onClick={() => setCreating(true)}>
            {t("new")}
          </Button>
        ) : null
      }
      overlay={
        creating ? (
          <NewTestDialog
            onClose={() => setCreating(false)}
            onCreated={(id) => router.push(testHref(id))}
          />
        ) : null
      }
    >
      <PlainTable<AbExperimentResponse>
        label={t("title")}
        rows={tests.data?.items ?? []}
        rowId={(row) => row.experiment_id}
        isLoading={tests.isLoading}
        error={tests.error}
        onRetry={() => void tests.refetch()}
        emptyTitle={t("emptyTitle")}
        emptyDescription={canManage ? t("emptyHint") : undefined}
        paging={
          total > PAGE_SIZE
            ? {
                kind: "pages",
                page,
                pageSize: PAGE_SIZE,
                total,
                onPageChange: (next) => write({ page: String(next) }),
              }
            : undefined
        }
        columns={[
          {
            id: "name",
            header: t("name"),
            cell: (row) => (
              <Link
                href={testHref(row.experiment_id)}
                className="app-focus rounded hover:underline"
              >
                <bdi>{row.name}</bdi>
              </Link>
            ),
          },
          {
            id: "set",
            header: t("set"),
            cell: (row) => <bdi>{setName(row.evaluation_set_id)}</bdi>,
          },
          {
            id: "variants",
            header: t("variants"),
            align: "end",
            cell: (row) => row.variants?.length ?? 0,
          },
          {
            id: "state",
            header: t("state"),
            cell: (row) => (
              <StateText
                tone={row.status === "failed" ? "danger" : "neutral"}
                label={t(`states.${row.status}`)}
              />
            ),
          },
          {
            id: "created",
            header: t("created"),
            cell: (row) => <When value={row.created_at} />,
          },
        ]}
      />
    </ListTemplate>
  );
}
