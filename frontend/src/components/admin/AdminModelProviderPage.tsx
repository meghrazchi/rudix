"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { Notice } from "@/components/admin/kit/Notice";
import { Facts, Section } from "@/components/admin/kit/Section";
import { ModelKeySourceHint } from "@/components/admin/model-keys/ModelKeySourceHint";
import { ModelChanges } from "@/components/admin/models/ModelChanges";
import { ModelSettingsForm } from "@/components/admin/models/ModelSettingsForm";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import {
  getEffectiveModelProviderPolicy,
  getModelProviderSettings,
  resetModelProviderSettings,
  type EffectiveModelProviderPolicyResponse,
} from "@/lib/api/model-provider-settings";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const isMissing = (error: unknown) =>
  isApiClientError(error) && error.status === 404;

/** The models that answer and search for the organization. */
export function AdminModelProviderPage() {
  const { state } = useAuthSession();
  if (!canViewAdminUsage(state.session?.role)) return <ForbiddenState />;
  return <Models />;
}

function Models() {
  const t = useTranslations("adminModelProvider");
  const queryClient = useQueryClient();
  const [open, setOpen] = useState<"edit" | "reset" | null>(null);
  const [note, setNote] = useState("");
  const [saved, setSaved] = useState(false);

  const policyQuery = useQuery({
    queryKey: queryKeys.modelProviderSettings.effectivePolicy,
    queryFn: getEffectiveModelProviderPolicy,
  });
  const settingsQuery = useQuery({
    queryKey: queryKeys.modelProviderSettings.settings,
    queryFn: getModelProviderSettings,
    // 404: the organization has not chosen anything yet.
    retry: (count, error) => !isMissing(error) && count < 2,
  });
  const settingsError = isMissing(settingsQuery.error)
    ? null
    : settingsQuery.error;
  const settings = settingsQuery.data ?? null;

  const reload = () => {
    setOpen(null);
    void queryClient.invalidateQueries({
      queryKey: queryKeys.modelProviderSettings.all,
    });
  };
  const resetMutation = useMutation({
    mutationFn: () => resetModelProviderSettings(note.trim() || undefined),
    onSuccess: () => {
      // After the reset the server answers 404: drop the old choice.
      queryClient.removeQueries({
        queryKey: queryKeys.modelProviderSettings.settings,
      });
      setNote("");
      setSaved(false);
      reload();
    },
  });

  const error = policyQuery.error ?? settingsError;
  const isLoading = policyQuery.isLoading || settingsQuery.isLoading;
  return (
    <TabPage
      description={t("explain")}
      actions={
        isLoading || error ? null : (
          <>
            {settings ? (
              <Button
                onClick={() => {
                  resetMutation.reset();
                  setOpen("reset");
                }}
              >
                {t("useDefaults")}
              </Button>
            ) : null}
            <Button
              variant="primary"
              onClick={() => {
                setSaved(false);
                setOpen("edit");
              }}
            >
              {t("change")}
            </Button>
          </>
        )
      }
    >
      <SectionState
        isLoading={isLoading}
        error={error}
        onRetry={() => {
          void policyQuery.refetch();
          void settingsQuery.refetch();
        }}
      >
        {saved ? (
          <Notice tone="success" onDismiss={() => setSaved(false)}>
            {t("saved")}
          </Notice>
        ) : null}
        {policyQuery.data ? <InUse policy={policyQuery.data} /> : null}
        <Section title={t("history.title")}>
          <ModelChanges />
        </Section>
      </SectionState>
      {open === "edit" ? (
        <ModelSettingsForm
          settings={settings}
          onClose={() => setOpen(null)}
          onSaved={() => {
            setSaved(true);
            reload();
          }}
        />
      ) : null}
      {open === "reset" ? (
        <ConfirmDialog
          open
          title={t("resetTitle")}
          description={
            <>
              <span className="mb-4 block">{t("resetDescription")}</span>
              <Field label={t("fields.changeNote")} hint={t("form.noteHint")}>
                <Input
                  value={note}
                  maxLength={1000}
                  onChange={(event) => setNote(event.target.value)}
                />
              </Field>
            </>
          }
          confirmLabel={t("useDefaults")}
          pending={resetMutation.isPending}
          error={
            resetMutation.isError
              ? getApiErrorMessage(resetMutation.error)
              : null
          }
          onConfirm={() => resetMutation.mutate()}
          onClose={() => {
            setNote("");
            setOpen(null);
          }}
        />
      ) : null}
    </TabPage>
  );
}

function InUse({ policy }: { policy: EffectiveModelProviderPolicyResponse }) {
  const t = useTranslations("adminModelProvider");
  return (
    <Section
      title={t("inUse")}
      description={t(
        policy.source === "org_override" ? "fromOrg" : "fromSystem",
      )}
    >
      <div className="space-y-5">
        {policy.llm_key_configured ? null : (
          <Notice tone="warning">{t("missingKeyWarning")}</Notice>
        )}
        <Facts
          columns={3}
          items={[
            { label: t("fields.llmModel"), value: policy.llm_model },
            {
              label: t("fields.provider"),
              value: (
                <>
                  {policy.provider}
                  <ModelKeySourceHint provider={policy.provider} />
                </>
              ),
            },
            {
              label: t("fields.embeddingModel"),
              value: policy.embedding_model,
            },
            {
              label: t("fields.fallbackModel"),
              value: policy.fallback_model ?? t("none"),
            },
            {
              label: t("fields.maxTokens"),
              value: policy.max_tokens ?? t("noLimit"),
            },
            {
              label: t("fields.wait"),
              value: t("seconds", { count: policy.timeout_seconds }),
            },
            { label: t("fields.maxRetries"), value: policy.max_retries },
            {
              label: t("fields.disabledModels"),
              value: policy.disabled_models.join(", ") || t("none"),
            },
          ]}
        />
      </div>
    </Section>
  );
}
