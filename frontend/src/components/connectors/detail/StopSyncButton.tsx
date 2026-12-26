"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { cancelSyncRun, type SyncRun } from "@/lib/api/connector-sync";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

/** Cancels a queued or running sync after a question. */
export function StopSyncButton({ run }: { run: SyncRun }) {
  const t = useTranslations("connectors.detail");
  const queryClient = useQueryClient();
  const [asked, setAsked] = useState(false);
  const cancel = useMutation({
    mutationFn: () => cancelSyncRun(run.id),
    onSuccess: () => setAsked(false),
    // Also after an error: the sync may have finished in the meantime.
    onSettled: () =>
      Promise.all(
        [
          queryKeys.connectorSyncRuns(run.connection_id),
          queryKeys.connectorSyncRun(run.id),
        ].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      ),
  });
  return (
    <>
      <Button
        size="sm"
        onClick={() => {
          cancel.reset();
          setAsked(true);
        }}
      >
        {t("actions.stopSync")}
      </Button>
      <ConfirmDialog
        open={asked}
        title={t("confirm.stopSyncTitle")}
        description={t("confirm.stopSync")}
        confirmLabel={t("actions.stopSync")}
        pending={cancel.isPending}
        error={cancel.error ? getApiErrorMessage(cancel.error) : null}
        onClose={() => setAsked(false)}
        onConfirm={() => cancel.mutate()}
      />
    </>
  );
}
