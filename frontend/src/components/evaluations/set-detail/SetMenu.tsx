"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { RowMenu, type MenuAction } from "@/components/admin/kit/RowMenu";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import {
  deleteEvaluationSet,
  duplicateEvaluationSet,
  exportEvaluationSet,
  publishEvaluationSet,
  type EvaluationSetResponse,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import { downloadBlob } from "@/lib/evaluations/run-format";

const SetFormDialog = dynamic(
  () =>
    import("@/components/evaluations/sets/SetFormDialog").then(
      (module) => module.SetFormDialog,
    ),
  { ssr: false },
);

const MEDIA = { csv: "text/csv", json: "application/json" } as const;

export type SetMessage = { tone: "success" | "danger"; text: string };

/** The less common actions of a set; publishing and deleting ask first. */
export function SetMenu({
  set,
  onMessage,
}: {
  set: EvaluationSetResponse;
  onMessage: (message: SetMessage) => void;
}) {
  const t = useTranslations("evaluations.set");
  const router = useRouter();
  const client = useQueryClient();
  const errorText = useErrorText();
  const { canManage, canEdit } = useEvaluationAccess();
  const [open, setOpen] = useState<"rename" | "publish" | "delete" | null>(
    null,
  );
  const setId = set.evaluation_set_id;
  const refresh = () => client.invalidateQueries({ queryKey: ["evaluations"] });
  const failed = (error: unknown) =>
    onMessage({ tone: "danger", text: errorText(error) as string });

  const duplicate = useMutation({
    mutationFn: () => duplicateEvaluationSet(setId),
    onSuccess: async (copy) => {
      await refresh();
      router.push(`/evaluations/sets/${copy.evaluation_set_id}`);
    },
    onError: failed,
  });
  const download = useMutation({
    mutationFn: async (format: "csv" | "json") => {
      const file = await exportEvaluationSet(setId, format);
      downloadBlob(
        new Blob([file.data], { type: MEDIA[format] }),
        `${set.name}.${format}`,
      );
    },
    onError: failed,
  });
  const publish = useMutation({
    mutationFn: () => publishEvaluationSet(setId),
    onSuccess: async () => {
      await refresh();
      setOpen(null);
      onMessage({ tone: "success", text: t("published") });
    },
  });
  const remove = useMutation({
    mutationFn: () => deleteEvaluationSet(setId),
    onSuccess: async () => {
      router.push("/evaluations");
      await client.invalidateQueries({ queryKey: queryKeys.evaluations.sets });
    },
  });

  const ask = (kind: "publish" | "delete") => () => {
    publish.reset();
    remove.reset();
    setOpen(kind);
  };
  const actions: MenuAction[] = [];
  if (canEdit) {
    actions.push(
      { label: t("rename"), onSelect: () => setOpen("rename") },
      {
        label: t("duplicate"),
        disabled: duplicate.isPending,
        onSelect: () => duplicate.mutate(),
      },
    );
  }
  if (canManage)
    actions.push({ label: t("publish"), onSelect: ask("publish") });
  if (canEdit) {
    actions.push(
      { label: t("exportCsv"), onSelect: () => download.mutate("csv") },
      { label: t("exportJson"), onSelect: () => download.mutate("json") },
    );
  }
  if (canManage) {
    actions.push({
      label: t("delete"),
      danger: true,
      onSelect: ask("delete"),
    });
  }
  const close = () => setOpen(null);
  return (
    <>
      <RowMenu name={set.name} actions={actions} />
      {open === "rename" ? (
        <SetFormDialog set={set} onClose={close} onSaved={close} />
      ) : null}
      <ConfirmDialog
        open={open === "publish"}
        destructive={false}
        title={t("publishTitle")}
        description={t("publishHint")}
        confirmLabel={t("publish")}
        pending={publish.isPending}
        error={errorText(publish.error)}
        onClose={close}
        onConfirm={() => publish.mutate()}
      />
      <ConfirmDialog
        open={open === "delete"}
        title={t("deleteTitle", { name: set.name })}
        description={t("deleteHint")}
        confirmLabel={t("delete")}
        pending={remove.isPending}
        error={errorText(remove.error)}
        onClose={close}
        onConfirm={() => remove.mutate()}
      />
    </>
  );
}
