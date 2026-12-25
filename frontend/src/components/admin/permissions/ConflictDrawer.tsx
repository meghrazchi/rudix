"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Facts } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import {
  SeverityText,
  conflictTypeName,
} from "@/components/admin/permissions/conflictWords";
import { useAccessWords } from "@/components/admin/permissions/permissionsShared";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getConflict, updateConflictStatus } from "@/lib/api/conflicts";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

/** One conflict: what collides, what to do, and its status. */
export function ConflictDrawer({
  conflictId,
  onClose,
  canManage,
}: {
  conflictId: string;
  onClose: () => void;
  canManage: boolean;
}) {
  const t = useTranslations("adminPermissions");
  const { resourceName, actionName } = useAccessWords();
  const queryClient = useQueryClient();
  const [note, setNote] = useState("");
  const {
    data: conflict,
    isLoading,
    error,
    refetch,
  } = useQuery({
    queryKey: queryKeys.adminPermissions.conflict(conflictId),
    queryFn: () => getConflict(conflictId),
  });
  const statusMutation = useMutation({
    mutationFn: (status: "investigating" | "resolved" | "dismissed") =>
      updateConflictStatus(conflictId, {
        status,
        resolution_note: note || null,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminPermissions.conflicts,
      });
      onClose();
    },
  });
  const isOpen =
    conflict?.status === "open" || conflict?.status === "investigating";

  return (
    <Drawer
      open
      onClose={onClose}
      title={
        conflict
          ? conflictTypeName(conflict.conflict_type)
          : t("conflicts.detailTitle")
      }
      footer={
        canManage && isOpen ? (
          <>
            {conflict.status === "open" ? (
              <Button
                onClick={() => statusMutation.mutate("investigating")}
                disabled={statusMutation.isPending}
              >
                {t("conflicts.markInvestigating")}
              </Button>
            ) : null}
            <Button
              onClick={() => statusMutation.mutate("dismissed")}
              disabled={statusMutation.isPending}
            >
              {t("conflicts.dismiss")}
            </Button>
            <Button
              variant="primary"
              onClick={() => statusMutation.mutate("resolved")}
              disabled={statusMutation.isPending}
            >
              {t("conflicts.markResolved")}
            </Button>
          </>
        ) : undefined
      }
    >
      <SectionState
        isLoading={isLoading}
        error={error}
        onRetry={() => void refetch()}
      >
        {conflict ? (
          <div className="space-y-6">
            <p>{conflict.conflict_summary ?? t("conflicts.noSummary")}</p>
            {conflict.remediation.length > 0 ? (
              <div>
                <h3 className="font-semibold">
                  {t("conflicts.suggestedRemediation")}
                </h3>
                <ul className="mt-2 list-disc space-y-1.5 ps-5">
                  {conflict.remediation.map((step) => (
                    <li key={step}>{step}</li>
                  ))}
                </ul>
              </div>
            ) : null}
            <Facts
              items={[
                {
                  label: t("columns.severity"),
                  value: <SeverityText severity={conflict.severity} />,
                },
                {
                  label: t("columns.status"),
                  value: t(`conflictStatuses.${conflict.status}`),
                },
                { label: t("rules.who"), value: conflict.subject_value },
                {
                  label: t("columns.action"),
                  value: actionName(conflict.action),
                },
                {
                  label: t("columns.resource"),
                  value: `${resourceName(conflict.resource_type)}: ${
                    conflict.resource_id ?? t("rules.allOfThem")
                  }`,
                },
                {
                  label: t("columns.detected"),
                  value: <When value={conflict.detected_at} />,
                },
                ...(conflict.grant_id
                  ? [{ label: t("columns.grantId"), value: conflict.grant_id }]
                  : []),
                ...(conflict.deny_id
                  ? [{ label: t("columns.denyId"), value: conflict.deny_id }]
                  : []),
              ]}
            />
            {canManage && isOpen ? (
              <Field label={t("conflicts.note")}>
                <Textarea
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                  rows={2}
                  maxLength={1024}
                />
              </Field>
            ) : null}
            {statusMutation.isError ? (
              <p role="alert" className="text-app-danger">
                {getApiErrorMessage(statusMutation.error)}
              </p>
            ) : null}
          </div>
        ) : null}
      </SectionState>
    </Drawer>
  );
}
