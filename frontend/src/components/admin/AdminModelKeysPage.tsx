"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { EmbeddingSettingsSection } from "@/components/admin/model-keys/EmbeddingSettingsSection";
import { ModelKeyDialog } from "@/components/admin/model-keys/ModelKeyDialog";
import { RemoveKeyDialog } from "@/components/admin/model-keys/RemoveKeyDialog";
import {
  knownReason,
  modelKeyErrorKey,
} from "@/components/admin/model-keys/errors";
import { useReauth } from "@/components/admin/model-keys/useReauth";
import { EmptyState } from "@/components/states/EmptyState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Switch } from "@/components/ui/Switch";
import type { TableColumn } from "@/components/ui/table/types";
import { isApiClientError } from "@/lib/api/errors";
import {
  listModelCredentials,
  revokeModelCredential,
  setModelCredential,
  updateModelCredentialPolicy,
  verifyModelCredential,
} from "@/lib/api/model-credentials";
import { queryKeys } from "@/lib/api/query";
import { useStepUp } from "@/lib/auth/use-step-up";
import { extractRequestIdFromError } from "@/lib/forbidden";
import {
  MODEL_CREDENTIAL_PROVIDERS,
  type ModelCredentialProvider,
  type ModelCredentialSummary,
  type VerificationReason,
} from "@/lib/schemas/model-credentials";
import { usePermissions } from "@/lib/use-permissions";

type VerifyOutcome =
  | { kind: "verified" }
  | { kind: "failed"; reason: VerificationReason | null }
  | { kind: "error"; error: unknown };

type Row = {
  provider: ModelCredentialProvider;
  credential: ModelCredentialSummary | undefined;
};
const rowProvider = (row: Row) => row.provider;

type DialogState =
  | { kind: "ownOnly" }
  | { kind: "set"; provider: ModelCredentialProvider }
  | { kind: "remove"; provider: ModelCredentialProvider }
  | null;

export function AdminModelKeysPage() {
  const t = useTranslations("adminModelKeys");
  const queryClient = useQueryClient();
  const { hasPermission } = usePermissions();
  const canView = hasPermission("model_credentials:view");
  const canManage = hasPermission("model_credentials:manage");
  const { runWithStepUp, stepUpDialog } = useStepUp();
  const { runWithReauth, reauthDialog } = useReauth();
  const [dialog, setDialog] = useState<DialogState>(null);
  const [verified, setVerified] = useState<{
    provider: ModelCredentialProvider;
    outcome: VerifyOutcome;
  } | null>(null);
  const [verifying, setVerifying] = useState<ModelCredentialProvider | null>(
    null,
  );

  const listQuery = useQuery({
    queryKey: queryKeys.modelCredentials.list,
    queryFn: listModelCredentials,
    enabled: canView,
  });

  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: queryKeys.modelCredentials.all });

  const policyMutation = useMutation({
    mutationFn: (ownKeysOnly: boolean) =>
      updateModelCredentialPolicy(ownKeysOnly),
    onSuccess: async () => {
      setDialog(null);
      await refresh();
    },
  });

  // Key changes are re-authenticated: the MFA step-up when it applies, else a
  // password check that yields a single-use token.
  async function saveKey(
    provider: ModelCredentialProvider,
    values: { api_key: string; label: string; base_url: string },
  ): Promise<void> {
    await runWithStepUp(() =>
      runWithReauth((token) =>
        setModelCredential(
          {
            provider,
            apiKey: values.api_key,
            label: values.label,
            baseUrl: values.base_url,
          },
          token,
        ),
      ),
    );
    setVerified(null);
    setDialog(null);
    await refresh();
  }

  async function removeKey(provider: ModelCredentialProvider): Promise<void> {
    await runWithStepUp(() =>
      runWithReauth((token) => revokeModelCredential(provider, token)),
    );
    setVerified(null);
    setDialog(null);
    await refresh();
  }

  async function verifyKey(provider: ModelCredentialProvider): Promise<void> {
    setVerifying(provider);
    setVerified(null);
    try {
      const result = await verifyModelCredential(provider);
      setVerified({
        provider,
        outcome: result.verified
          ? { kind: "verified" }
          : { kind: "failed", reason: result.reason ?? null },
      });
      await refresh();
    } catch (error) {
      setVerified({ provider, outcome: { kind: "error", error } });
    } finally {
      setVerifying(null);
    }
  }

  function outcomeText(outcome: VerifyOutcome): string {
    if (outcome.kind === "verified") return t("card.verifyOk");
    const reason =
      outcome.kind === "failed" ? outcome.reason : knownReason(outcome.error);
    if (reason) return t(`reasons.${reason}`);
    return t(
      outcome.kind === "failed" ? "card.verifyFailed" : "card.verifyError",
    );
  }

  const columns = useMemo<TableColumn<Row>[]>(
    () => [
      {
        id: "provider",
        header: t("card.provider"),
        cell: ({ provider }) => t(`providers.${provider}`),
      },
      {
        id: "key",
        header: t("card.key"),
        cell: ({ credential }) =>
          credential ? (
            <>
              <span className="block break-words">{credential.label}</span>
              <span dir="ltr" className="text-app-ink-subtle text-[13px]">
                ••••{credential.last4}
              </span>
            </>
          ) : (
            t("status.none")
          ),
      },
      {
        id: "status",
        header: t("card.status"),
        cell: ({ credential }) =>
          credential?.status === "invalid" ? (
            <StateText tone="danger" label={t("card.invalidNote")} />
          ) : credential ? (
            t("status.active")
          ) : (
            t("card.noKey")
          ),
      },
      {
        id: "verified",
        header: t("card.lastVerified"),
        cell: ({ credential }) =>
          credential ? (
            <When value={credential.last_verified_at} empty={t("card.never")} />
          ) : (
            "-"
          ),
      },
      {
        id: "used",
        header: t("card.lastUsed"),
        cell: ({ credential }) =>
          credential ? (
            <When value={credential.last_used_at} empty={t("card.never")} />
          ) : (
            "-"
          ),
      },
    ],
    [t],
  );

  const policyError = policyMutation.isError
    ? t(`errors.${modelKeyErrorKey(policyMutation.error)}`)
    : null;
  const error = listQuery.error;
  if (!canView || (isApiClientError(error) && error.status === 403)) {
    return (
      <ForbiddenState
        title={t("access.title")}
        description={t("access.description")}
        requestId={error ? extractRequestIdFromError(error) : null}
      />
    );
  }
  if (isApiClientError(error) && error.status === 404) {
    return (
      <TabPage>
        <EmptyState
          title={t("states.notEnabledTitle")}
          description={t("states.notEnabledDescription")}
        />
      </TabPage>
    );
  }

  const data = listQuery.data;
  const byProvider = new Map(data?.items.map((item) => [item.provider, item]));
  const rows: Row[] = data
    ? MODEL_CREDENTIAL_PROVIDERS.map((provider) => ({
        provider,
        credential: byProvider.get(provider),
      }))
    : [];

  function rowActions({ provider, credential }: Row): MenuAction[] {
    if (!canManage) return [];
    const disabled = verifying !== null;
    const set = {
      label: t(credential ? "actions.rotate" : "actions.set"),
      disabled,
      onSelect: () => setDialog({ kind: "set", provider }),
    };
    if (!credential) return [set];
    return [
      {
        label: t("actions.verify"),
        disabled,
        onSelect: () => void verifyKey(provider),
      },
      set,
      {
        label: t("actions.remove"),
        danger: true,
        disabled,
        onSelect: () => setDialog({ kind: "remove", provider }),
      },
    ];
  }

  const existing =
    dialog?.kind === "set" ? byProvider.get(dialog.provider) : undefined;
  return (
    <TabPage description={t("header.description")}>
      {verified ? (
        <Notice
          tone={verified.outcome.kind === "verified" ? "success" : "danger"}
          onDismiss={() => setVerified(null)}
        >
          {t(`providers.${verified.provider}`)}: {outcomeText(verified.outcome)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("header.title")}
        columns={columns}
        rows={rows}
        rowId={rowProvider}
        rowLabel={(row) => t(`providers.${row.provider}`)}
        rowActions={rowActions}
        isLoading={listQuery.isLoading}
        error={error}
        onRetry={() => void listQuery.refetch()}
      />
      {data ? (
        <div className="space-y-8 pt-2">
          <Section title={t("policy.section")}>
            <div className="max-w-2xl space-y-3">
              <Switch
                label={t("policy.title")}
                description={t("policy.description")}
                checked={data.own_keys_only}
                disabled={!canManage || policyMutation.isPending}
                onCheckedChange={(on) => {
                  policyMutation.reset();
                  // Without the platform keys some models may stop answering.
                  if (on) setDialog({ kind: "ownOnly" });
                  else policyMutation.mutate(false);
                }}
              />
              {data.platform_key_fallback_enabled ? null : (
                <p role="note" className="text-app-ink-muted text-sm">
                  {t("policy.noPlatformKeys")}
                </p>
              )}
              {policyMutation.isError && !dialog ? (
                <Notice tone="danger">{policyError}</Notice>
              ) : null}
            </div>
          </Section>
          <EmbeddingSettingsSection canManage={canManage} />
        </div>
      ) : null}
      {dialog?.kind === "ownOnly" ? (
        <ConfirmDialog
          open
          title={t("policy.confirmTitle")}
          description={t("policy.confirmDescription")}
          confirmLabel={t("policy.confirm")}
          pending={policyMutation.isPending}
          error={policyError}
          onConfirm={() => policyMutation.mutate(true)}
          onClose={() => {
            policyMutation.reset();
            setDialog(null);
          }}
        />
      ) : null}
      {dialog?.kind === "set" ? (
        <ModelKeyDialog
          provider={dialog.provider}
          rotating={Boolean(existing)}
          initialLabel={existing?.label ?? ""}
          onSubmit={(values) => saveKey(dialog.provider, values)}
          onClose={() => setDialog(null)}
        />
      ) : null}
      {dialog?.kind === "remove" ? (
        <RemoveKeyDialog
          provider={dialog.provider}
          onConfirm={() => removeKey(dialog.provider)}
          onClose={() => setDialog(null)}
        />
      ) : null}
      {reauthDialog}
      {stepUpDialog}
    </TabPage>
  );
}
