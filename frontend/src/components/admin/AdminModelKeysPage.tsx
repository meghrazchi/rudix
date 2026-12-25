"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { EmbeddingSettingsSection } from "@/components/admin/model-keys/EmbeddingSettingsSection";
import { ModelKeyDialog } from "@/components/admin/model-keys/ModelKeyDialog";
import {
  ProviderKeyCard,
  type VerifyOutcome,
} from "@/components/admin/model-keys/ProviderKeyCard";
import { RemoveKeyDialog } from "@/components/admin/model-keys/RemoveKeyDialog";
import { modelKeyErrorKey } from "@/components/admin/model-keys/errors";
import { useReauth } from "@/components/admin/model-keys/useReauth";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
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
  type ModelCredentialList,
  type ModelCredentialProvider,
} from "@/lib/schemas/model-credentials";
import { usePermissions } from "@/lib/use-permissions";

type DialogState =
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
  const [outcomes, setOutcomes] = useState<
    Partial<Record<ModelCredentialProvider, VerifyOutcome>>
  >({});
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
    onSuccess: refresh,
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
    setOutcomes((prev) => ({ ...prev, [provider]: undefined }));
    setDialog(null);
    await refresh();
  }

  async function removeKey(provider: ModelCredentialProvider): Promise<void> {
    await runWithStepUp(() =>
      runWithReauth((token) => revokeModelCredential(provider, token)),
    );
    setOutcomes((prev) => ({ ...prev, [provider]: undefined }));
    setDialog(null);
    await refresh();
  }

  async function verifyKey(provider: ModelCredentialProvider): Promise<void> {
    setVerifying(provider);
    try {
      const result = await verifyModelCredential(provider);
      setOutcomes((prev) => ({
        ...prev,
        [provider]: result.verified
          ? { kind: "verified" }
          : { kind: "failed", reason: result.reason ?? null },
      }));
      await refresh();
    } catch (error) {
      setOutcomes((prev) => ({
        ...prev,
        [provider]: { kind: "error", error },
      }));
    } finally {
      setVerifying(null);
    }
  }

  const error = listQuery.error;
  if (!canView || (isApiClientError(error) && error.status === 403)) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("access.title")}
          description={t("access.description")}
          requestId={error ? extractRequestIdFromError(error) : null}
          compact={false}
        />
      </section>
    );
  }

  const data = listQuery.data;
  const byProvider = new Map(data?.items.map((item) => [item.provider, item]));

  let body: ReactNode;
  if (listQuery.isLoading) {
    body = <LoadingState compact title={t("states.loading")} />;
  } else if (isApiClientError(error) && error.status === 404) {
    body = (
      <EmptyState
        title={t("states.notEnabledTitle")}
        description={t("states.notEnabledDescription")}
      />
    );
  } else if (error) {
    body = (
      <ErrorState
        title={t("states.errorTitle")}
        error={error}
        onRetry={() => void listQuery.refetch()}
        retryLabel={t("states.retry")}
      />
    );
  } else {
    // Loaded without error: the query is enabled for viewers and has data.
    const loaded = data as ModelCredentialList;
    body = (
      <>
        {loaded.items.length === 0 ? (
          <p role="note" className="text-app-ink-muted text-sm">
            {t("states.empty")}
          </p>
        ) : null}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          {MODEL_CREDENTIAL_PROVIDERS.map((provider) => (
            <ProviderKeyCard
              key={provider}
              provider={provider}
              credential={byProvider.get(provider)}
              canManage={canManage}
              busy={verifying !== null}
              outcome={outcomes[provider]}
              onSet={() => setDialog({ kind: "set", provider })}
              onVerify={() => void verifyKey(provider)}
              onRemove={() => setDialog({ kind: "remove", provider })}
            />
          ))}
        </div>
        <article className="border-app-border bg-app-surface rounded-lg border p-5">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h2
                id="own-keys-only-label"
                className="text-app-ink text-lg font-semibold"
              >
                {t("policy.title")}
              </h2>
              <p
                id="own-keys-only-help"
                className="text-app-ink-muted mt-1 max-w-2xl text-sm"
              >
                {t("policy.description")}
              </p>
              {!loaded.platform_key_fallback_enabled ? (
                <p role="note" className="text-app-ink-muted mt-2 text-[13px]">
                  {t("policy.noPlatformKeys")}
                </p>
              ) : null}
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={loaded.own_keys_only}
              aria-labelledby="own-keys-only-label"
              aria-describedby="own-keys-only-help"
              disabled={!canManage || policyMutation.isPending}
              onClick={() => policyMutation.mutate(!loaded.own_keys_only)}
              className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-60 ${
                loaded.own_keys_only ? "bg-app-accent" : "bg-app-border-control"
              }`}
            >
              <span
                aria-hidden="true"
                className={`bg-app-surface absolute top-0.5 h-5 w-5 rounded-full transition-all ${
                  loaded.own_keys_only ? "start-5" : "start-0.5"
                }`}
              />
            </button>
          </div>
          {policyMutation.isError ? (
            <p role="alert" className="text-app-danger mt-3 text-sm">
              {t(`errors.${modelKeyErrorKey(policyMutation.error)}`)}
            </p>
          ) : null}
        </article>
        <EmbeddingSettingsSection canManage={canManage} />
      </>
    );
  }

  const existing = dialog ? byProvider.get(dialog.provider) : undefined;
  return (
    <section className="space-y-6 px-4 py-5 lg:px-8 lg:py-8">
      <header className="border-app-border bg-app-surface rounded-lg border p-5">
        <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
          {t("header.eyebrow")}
        </p>
        <h1 className="text-app-ink mb-2 text-2xl font-semibold lg:text-3xl">
          {t("header.title")}
        </h1>
        <p className="text-app-ink-muted max-w-3xl text-sm">
          {t("header.description")}
        </p>
      </header>
      {body}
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
    </section>
  );
}
