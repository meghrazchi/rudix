"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { modelKeyErrorKey } from "@/components/admin/model-keys/errors";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { isApiClientError } from "@/lib/api/errors";
import { changeOrgEmbedding, getOrgEmbedding } from "@/lib/api/org-embedding";
import { queryKeys } from "@/lib/api/query";
import type { OrgEmbeddingStatus } from "@/lib/schemas/org-embedding";

/**
 * Owner-only embedding provider and model for the organization (R11-08 API).
 * Hidden while organization keys are off (404). Switching builds a new index
 * generation in the background while the current one keeps serving queries.
 */
export function EmbeddingSettingsSection({
  canManage,
}: {
  canManage: boolean;
}) {
  const t = useTranslations("adminModelKeys.embedding");
  const te = useTranslations("adminModelKeys");
  const queryClient = useQueryClient();
  const [choice, setChoice] = useState<string>("");
  const [confirming, setConfirming] = useState(false);
  const query = useQuery({
    queryKey: queryKeys.orgEmbedding.status,
    queryFn: getOrgEmbedding,
    retry: false,
  });
  const mutation = useMutation({
    mutationFn: changeOrgEmbedding,
    onSuccess: async () => {
      setConfirming(false);
      setChoice("");
      await queryClient.invalidateQueries({
        queryKey: queryKeys.orgEmbedding.all,
      });
    },
  });

  if (query.isLoading) return null;
  if (isApiClientError(query.error) && query.error.status === 404) return null;
  if (query.error) {
    return <Notice tone="danger">{t("loadError")}</Notice>;
  }

  const { current, building, providers, notice } =
    query.data as OrgEmbeddingStatus;
  const options = providers
    .filter((p) => p.supports_embeddings && p.available)
    .flatMap((p) =>
      p.models.map((m) => ({
        value: `${p.provider}::${m.model}`,
        provider: p.provider,
        model: m.model,
      })),
    );
  const selected = options.find((o) => o.value === choice);

  return (
    <Section title={t("title")} description={t("description")}>
      <div className="space-y-4 text-sm">
        <p className="text-app-ink" data-testid="embedding-current">
          {t("current", { provider: current.provider, model: current.model })}
        </p>
        {building ? (
          <p role="status" className="text-app-ink-muted">
            {t("building", {
              provider: building.provider,
              model: building.model,
              done: building.documents_done,
              total: building.documents_total,
            })}
          </p>
        ) : null}
        {notice === "add_embedding_key" ? (
          <Notice tone="warning">{t("noticeAddKey")}</Notice>
        ) : null}
        {notice === "platform_embedding_key" ? (
          <Notice tone="info">{t("noticePlatformKey")}</Notice>
        ) : null}
        {canManage && options.length > 0 && !building ? (
          <div className="flex max-w-lg flex-wrap items-end gap-3">
            <div className="min-w-0 flex-1">
              <Field label={t("selectLabel")}>
                <Select
                  value={choice}
                  onChange={(event) => setChoice(event.target.value)}
                >
                  <option value="">{t("selectPlaceholder")}</option>
                  {options.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.provider} / {option.model}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Button
              disabled={!selected}
              onClick={() => {
                mutation.reset();
                setConfirming(true);
              }}
            >
              {t("switch")}
            </Button>
          </div>
        ) : null}
      </div>
      {selected && confirming ? (
        <ConfirmDialog
          open
          destructive={false}
          title={t("confirmTitle", { model: selected.model })}
          description={t("confirm")}
          confirmLabel={t("confirmAction")}
          pending={mutation.isPending}
          error={
            mutation.isError
              ? te(`errors.${modelKeyErrorKey(mutation.error)}`)
              : null
          }
          onConfirm={() =>
            mutation.mutate({
              provider: selected.provider,
              model: selected.model,
            })
          }
          onClose={() => setConfirming(false)}
        />
      ) : null}
    </Section>
  );
}
