"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { RowMenu, type MenuAction } from "@/components/admin/kit/RowMenu";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { TestResult } from "@/components/evaluations/ab-tests/TestResult";
import { useVariantSetup } from "@/components/evaluations/ab-tests/use-variant-setup";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import {
  approveVariant,
  deleteAbExperiment,
  getAbExperiment,
  rejectVariant,
  removeVariant,
  startExperimentRun,
  type AbVariantResponse,
} from "@/lib/api/ab-testing";
import { queryKeys } from "@/lib/api/query";

const VariantDialog = dynamic(
  () =>
    import("@/components/evaluations/ab-tests/VariantDialog").then(
      (module) => module.VariantDialog,
    ),
  { ssr: false },
);

type Open =
  | { kind: "add" }
  | { kind: "delete" }
  | { kind: "remove"; variant: AbVariantResponse };

/** One test: its variants, and how they did against the first one. */
export function AbTestPage({ testId }: { testId: string }) {
  const t = useTranslations("evaluations.abTest");
  const router = useRouter();
  const client = useQueryClient();
  const errorText = useErrorText();
  const variantSetup = useVariantSetup();
  const { canManage } = useEvaluationAccess();
  const [open, setOpen] = useState<Open | null>(null);
  const sets = useQuestionSets();
  const query = useQuery({
    queryKey: queryKeys.evaluations.abTests({ testId }),
    queryFn: () => getAbExperiment(testId),
  });
  const refresh = () =>
    client.invalidateQueries({ queryKey: ["evaluations", "ab-tests"] });
  const act = useMutation({
    mutationFn: async (action: () => Promise<unknown>) => action(),
    onSuccess: async () => {
      setOpen(null);
      await refresh();
    },
  });
  const removeTest = useMutation({
    mutationFn: () => deleteAbExperiment(testId),
    onSuccess: async () => {
      router.push("/evaluations/ab-tests");
      await client.invalidateQueries({
        queryKey: queryKeys.evaluations.abTests({ limit: 25, offset: 0 }),
      });
    },
  });
  const back = { href: "/evaluations/ab-tests", label: t("back") };
  const test = query.data;
  if (!test) {
    return (
      <DetailTemplate title={t("title")} back={back}>
        <SectionState
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
        >
          {null}
        </SectionState>
      </DetailTemplate>
    );
  }

  const variants = test.variants ?? [];
  const set = sets.data?.items.find(
    (item) => item.evaluation_set_id === test.evaluation_set_id,
  );
  const variantActions = (variant: AbVariantResponse): MenuAction[] => {
    const id = variant.variant_id;
    const decide = variant.approval_status === "pending";
    return [
      ...(decide
        ? [
            {
              label: t("approve"),
              onSelect: () => act.mutate(() => approveVariant(testId, id)),
            },
            {
              label: t("reject"),
              onSelect: () => act.mutate(() => rejectVariant(testId, id)),
            },
          ]
        : []),
      {
        label: t("remove"),
        danger: true,
        onSelect: () => {
          act.reset();
          setOpen({ kind: "remove", variant });
        },
      },
    ];
  };
  return (
    <DetailTemplate
      title={test.name}
      description={test.description}
      back={back}
      status={
        <StateText
          tone={test.status === "failed" ? "danger" : "neutral"}
          label={t(`states.${test.status}`)}
        />
      }
      actions={
        canManage ? (
          <>
            <RowMenu
              name={test.name}
              actions={[
                {
                  label: t("delete"),
                  danger: true,
                  onSelect: () => setOpen({ kind: "delete" }),
                },
              ]}
            />
            <Button
              variant="primary"
              loading={act.isPending}
              disabled={variants.length < 2 || test.status === "running"}
              onClick={() => act.mutate(() => startExperimentRun(testId))}
            >
              {t("start")}
            </Button>
          </>
        ) : null
      }
      notice={
        act.error && open === null ? (
          <Notice tone="danger">{errorText(act.error)}</Notice>
        ) : null
      }
      facts={[
        {
          label: t("set"),
          value: (
            <Link
              href={`/evaluations/sets/${test.evaluation_set_id}`}
              className="app-focus rounded hover:underline"
            >
              <bdi>{set?.name ?? t("openSet")}</bdi>
            </Link>
          ),
        },
        { label: t("created"), value: <When value={test.created_at} /> },
      ]}
    >
      <Section
        title={t("variants")}
        description={variants.length < 2 ? t("needTwo") : t("variantsHint")}
        actions={
          canManage ? (
            <Button onClick={() => setOpen({ kind: "add" })}>
              {t("addVariant")}
            </Button>
          ) : null
        }
      >
        <AdminTable<AbVariantResponse>
          label={t("variants")}
          columnChoice={false}
          rows={variants}
          rowId={(row) => row.variant_id}
          rowLabel={(row) => row.label}
          rowActions={canManage ? variantActions : undefined}
          emptyTitle={t("noVariants")}
          columns={[
            {
              id: "name",
              header: t("variant"),
              cell: (row) => <bdi>{row.label}</bdi>,
            },
            {
              id: "setup",
              header: t("setup"),
              cell: (row) => variantSetup(row),
            },
            {
              id: "decision",
              header: t("decision"),
              cell: (row) => t(`decisions.${row.approval_status}`),
            },
          ]}
        />
      </Section>
      <TestResult testId={testId} />
      {open?.kind === "add" ? (
        <VariantDialog testId={testId} onClose={() => setOpen(null)} />
      ) : null}
      {open?.kind === "remove" ? (
        <ConfirmDialog
          open
          title={t("removeTitle", { name: open.variant.label })}
          description={t("removeHint")}
          confirmLabel={t("remove")}
          pending={act.isPending}
          error={errorText(act.error)}
          onClose={() => {
            act.reset();
            setOpen(null);
          }}
          onConfirm={() =>
            act.mutate(() => removeVariant(testId, open.variant.variant_id))
          }
        />
      ) : null}
      {open?.kind === "delete" ? (
        <ConfirmDialog
          open
          title={t("deleteTitle", { name: test.name })}
          description={t("deleteHint")}
          confirmLabel={t("delete")}
          pending={removeTest.isPending}
          error={errorText(removeTest.error)}
          onClose={() => setOpen(null)}
          onConfirm={() => removeTest.mutate()}
        />
      ) : null}
    </DetailTemplate>
  );
}
