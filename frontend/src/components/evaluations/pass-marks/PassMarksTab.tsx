"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { PassMarkDrawer } from "@/components/evaluations/pass-marks/PassMarkDrawer";
import { PassMarkForm } from "@/components/evaluations/pass-marks/PassMarkForm";
import { setLimits } from "@/components/evaluations/pass-marks/thresholds";
import { useLimitText } from "@/components/evaluations/pass-marks/use-limit-text";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import {
  deleteQualityGate,
  listQualityGates,
  type QualityGateResponse,
} from "@/lib/api/quality-gates";
import { queryKeys } from "@/lib/api/query";

type Mark = QualityGateResponse;
type Open =
  | { kind: "edit"; mark?: Mark }
  | { kind: "delete"; mark: Mark }
  | { kind: "results"; mark: Mark };

/** What counts as good enough. The marks belong to the whole organization. */
export function PassMarksTab({ setId }: { setId: string }) {
  const t = useTranslations("evaluations.passMarks");
  const client = useQueryClient();
  const errorText = useErrorText();
  const limitText = useLimitText();
  const { canManage } = useEvaluationAccess();
  const [open, setOpen] = useState<Open | null>(null);
  const marks = useQuery({
    queryKey: queryKeys.evaluations.passMarks("list"),
    queryFn: () => listQualityGates({ limit: 100 }),
  });
  const remove = useMutation({
    mutationFn: (mark: Mark) => deleteQualityGate(mark.quality_gate_id),
    onSuccess: async () => {
      await client.invalidateQueries({
        queryKey: queryKeys.evaluations.passMarks("list"),
      });
      setOpen(null);
    },
  });
  const close = () => setOpen(null);
  return (
    <>
      <p className="text-app-ink-muted mb-4 max-w-2xl text-sm">{t("hint")}</p>
      <AdminTable<Mark>
        label={t("title")}
        columnChoice={false}
        rows={marks.data?.items ?? []}
        rowId={(row) => row.quality_gate_id}
        rowLabel={(row) => row.name}
        onRowOpen={(mark) => setOpen({ kind: "results", mark })}
        rowActions={
          canManage
            ? (mark) => [
                {
                  label: t("edit"),
                  onSelect: () => setOpen({ kind: "edit", mark }),
                },
                {
                  label: t("delete"),
                  danger: true,
                  onSelect: () => {
                    remove.reset();
                    setOpen({ kind: "delete", mark });
                  },
                },
              ]
            : undefined
        }
        toolbarActions={
          canManage ? (
            <Button onClick={() => setOpen({ kind: "edit" })}>
              {t("new")}
            </Button>
          ) : null
        }
        isLoading={marks.isLoading}
        error={marks.error}
        onRetry={() => void marks.refetch()}
        emptyTitle={t("emptyTitle")}
        emptyDescription={t("emptyHint")}
        columns={[
          {
            id: "name",
            header: t("name"),
            cell: (row) => <bdi>{row.name}</bdi>,
          },
          {
            id: "limits",
            header: t("limits"),
            cell: (row) => (
              <ul>
                {setLimits(row.thresholds).map(({ key, value }) => (
                  <li key={key}>{limitText(key, value)}</li>
                ))}
              </ul>
            ),
          },
        ]}
      />
      {open?.kind === "edit" ? (
        <PassMarkForm mark={open.mark} onClose={close} />
      ) : null}
      {open?.kind === "results" ? (
        <PassMarkDrawer mark={open.mark} setId={setId} onClose={close} />
      ) : null}
      {open?.kind === "delete" ? (
        <ConfirmDialog
          open
          title={t("deleteTitle", { name: open.mark.name })}
          description={t("deleteHint")}
          confirmLabel={t("delete")}
          pending={remove.isPending}
          error={errorText(remove.error)}
          onClose={close}
          onConfirm={() => remove.mutate(open.mark)}
        />
      ) : null}
    </>
  );
}
