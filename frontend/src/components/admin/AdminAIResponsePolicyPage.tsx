"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PolicyDecisions } from "@/components/admin/ai-response-policy/PolicyDecisions";
import { PolicyForm } from "@/components/admin/ai-response-policy/PolicyForm";
import { PolicyTest } from "@/components/admin/ai-response-policy/PolicyTest";
import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { Section } from "@/components/admin/kit/Section";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import {
  activateAiResponsePolicy,
  deactivateAiResponsePolicy,
  deleteAiResponsePolicy,
  listAiResponsePolicies,
  type AiResponsePolicyResponse,
} from "@/lib/api/ai-response-policy";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { useAuthSession } from "@/lib/use-auth-session";

const LIMITS = { limit: 50, offset: 0 };
const policyId = (policy: AiResponsePolicyResponse) => policy.policy_id;
const policyName = (policy: AiResponsePolicyResponse) => policy.policy_name;

const STEPS = {
  activate: activateAiResponsePolicy,
  deactivate: deactivateAiResponsePolicy,
  delete: deleteAiResponsePolicy,
} as const;
type Step = keyof typeof STEPS;
type Open =
  | { kind: "form"; policy: AiResponsePolicyResponse | null }
  | { kind: "test" | Step; policy: AiResponsePolicyResponse };

/** Rules every answer must follow; one set is in use at a time. */
export function AdminAIResponsePolicyPage() {
  const { state } = useAuthSession();
  const role =
    state.status === "authenticated" ? state.session?.role : undefined;
  if (role !== "owner" && role !== "admin") return <ForbiddenState />;
  return <AnswerRules />;
}

function AnswerRules() {
  const t = useTranslations("adminAnswerRules");
  const queryClient = useQueryClient();
  const [open, setOpen] = useState<Open | null>(null);
  const query = useQuery({
    queryKey: queryKeys.aiResponsePolicy.list(LIMITS),
    queryFn: () => listAiResponsePolicies(LIMITS),
  });
  const stepMutation = useMutation({
    mutationFn: async ({ step, id }: { step: Step; id: string }) => {
      await STEPS[step](id);
    },
    onSuccess: (_, { step }) => {
      setOpen(null);
      void invalidateAfterMutation(queryClient, `ai-response-policy.${step}`);
    },
  });

  const policies = query.data?.items ?? [];
  const inUse = policies.find((policy) => policy.is_active);
  const columns = useMemo<TableColumn<AiResponsePolicyResponse>[]>(
    () => [
      {
        id: "name",
        header: t("fields.name"),
        cell: (policy) => (
          <>
            <span className="block break-words">{policy.policy_name}</span>
            {policy.description ? (
              <span className="text-app-ink-subtle line-clamp-2 text-[13px] font-normal">
                {policy.description}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "status",
        header: t("status"),
        cell: (policy) => t(policy.is_active ? "inUse" : "notInUse"),
      },
      {
        id: "citations",
        header: t("fields.citations"),
        cell: (policy) => t(`citations.${policy.citation_mode}`),
      },
      {
        id: "confidence",
        header: t("fields.confidence"),
        cell: (policy) => policy.min_confidence_threshold || t("none"),
        align: "end",
      },
      {
        id: "blocked",
        header: t("fields.blocked"),
        cell: (policy) => (
          <span className="line-clamp-2">
            {policy.blocked_topics.join(", ") || t("none")}
          </span>
        ),
      },
    ],
    [t],
  );

  function rowActions(policy: AiResponsePolicyResponse): MenuAction[] {
    const show = (kind: "form" | "test" | Step) => () => {
      stepMutation.reset();
      setOpen({ kind, policy });
    };
    const common = [
      { label: t("actions.edit"), onSelect: show("form") },
      { label: t("actions.test"), onSelect: show("test") },
    ];
    return policy.is_active
      ? [
          ...common,
          { label: t("actions.deactivate"), onSelect: show("deactivate") },
        ]
      : [
          ...common,
          { label: t("actions.activate"), onSelect: show("activate") },
          {
            label: t("actions.delete"),
            danger: true,
            onSelect: show("delete"),
          },
        ];
  }

  return (
    <TabPage
      description={t("explain")}
      actions={
        <Button
          variant="primary"
          onClick={() => setOpen({ kind: "form", policy: null })}
        >
          {t("add")}
        </Button>
      }
    >
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={policies}
        rowId={policyId}
        rowLabel={policyName}
        rowActions={rowActions}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
      />
      <Section title={t("decisions.title")}>
        <PolicyDecisions />
      </Section>
      {open?.kind === "form" ? (
        <PolicyForm policy={open.policy} onClose={() => setOpen(null)} />
      ) : null}
      {open?.kind === "test" ? (
        <PolicyTest policy={open.policy} onClose={() => setOpen(null)} />
      ) : null}
      {open && open.kind !== "form" && open.kind !== "test" ? (
        <ConfirmDialog
          open
          title={t(`${open.kind}Dialog.title`, {
            name: open.policy.policy_name,
          })}
          description={
            open.kind === "activate" && inUse
              ? `${t("activateDialog.description")} ${t("activateDialog.replaces", { name: inUse.policy_name })}`
              : t(`${open.kind}Dialog.description`)
          }
          confirmLabel={t(`actions.${open.kind}`)}
          destructive={open.kind !== "activate"}
          pending={stepMutation.isPending}
          error={
            stepMutation.isError ? getApiErrorMessage(stepMutation.error) : null
          }
          onConfirm={() =>
            stepMutation.mutate({
              step: open.kind as Step,
              id: open.policy.policy_id,
            })
          }
          onClose={() => setOpen(null)}
        />
      ) : null}
    </TabPage>
  );
}
