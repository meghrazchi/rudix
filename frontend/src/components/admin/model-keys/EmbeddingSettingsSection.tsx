"use client";

import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Input";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { modelKeyErrorKey } from "@/components/admin/model-keys/errors";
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
    return (
      <p role="alert" className="text-app-danger text-sm">
        {t("loadError")}
      </p>
    );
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
    <article className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink text-lg font-semibold">{t("title")}</h2>
      <p className="text-app-ink-muted mt-1 max-w-2xl text-sm">
        {t("description")}
      </p>
      <p className="text-app-ink mt-3 text-sm" data-testid="embedding-current">
        {t("current", { provider: current.provider, model: current.model })}
      </p>
      {building ? (
        <p role="status" className="text-app-ink-muted mt-2 text-sm">
          {t("building", {
            provider: building.provider,
            model: building.model,
            done: building.documents_done,
            total: building.documents_total,
          })}
        </p>
      ) : null}
      {notice === "add_embedding_key" ? (
        <p role="note" className="text-app-warning mt-2 text-sm">
          {t("noticeAddKey")}
        </p>
      ) : null}
      {notice === "platform_embedding_key" ? (
        <p role="note" className="text-app-ink-muted mt-2 text-sm">
          {t("noticePlatformKey")}
        </p>
      ) : null}
      {canManage && options.length > 0 && !building ? (
        <div className="mt-4 flex flex-wrap items-end gap-3">
          <label className="text-app-ink text-sm">
            <span className="block text-[13px] font-semibold">
              {t("selectLabel")}
            </span>
            <Select
              value={choice}
              onChange={(event) => {
                setChoice(event.target.value);
                setConfirming(false);
              }}
              className="mt-1"
            >
              <option value="">{t("selectPlaceholder")}</option>
              {options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.provider} / {o.model}
                </option>
              ))}
            </Select>
          </label>
          {selected && !confirming ? (
            <Button onClick={() => setConfirming(true)} variant="primary">
              {t("switch")}
            </Button>
          ) : null}
        </div>
      ) : null}
      {selected && confirming ? (
        <div role="alertdialog" className="text-app-ink mt-3 text-sm">
          <p>{t("confirm")}</p>
          <div className="mt-2 flex gap-2">
            <Button
              disabled={mutation.isPending}
              onClick={() =>
                mutation.mutate({
                  provider: selected.provider,
                  model: selected.model,
                })
              }
              variant="primary"
            >
              {t("confirmAction")}
            </Button>
            <Button onClick={() => setConfirming(false)}>{t("cancel")}</Button>
          </div>
        </div>
      ) : null}
      {mutation.isError ? (
        <p role="alert" className="text-app-danger mt-3 text-sm">
          {te(`errors.${modelKeyErrorKey(mutation.error)}`)}
        </p>
      ) : null}
    </article>
  );
}
