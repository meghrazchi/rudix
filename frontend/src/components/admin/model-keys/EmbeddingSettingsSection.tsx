"use client";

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
      <p role="alert" className="text-sm text-rose-700">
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
    <article className="rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm">
      <h2 className="text-lg font-bold text-[#2a2640]">{t("title")}</h2>
      <p className="mt-1 max-w-2xl text-sm text-[#68647b]">
        {t("description")}
      </p>
      <p
        className="mt-3 text-sm text-[#2a2640]"
        data-testid="embedding-current"
      >
        {t("current", { provider: current.provider, model: current.model })}
      </p>
      {building ? (
        <p role="status" className="mt-2 text-sm text-[#68647b]">
          {t("building", {
            provider: building.provider,
            model: building.model,
            done: building.documents_done,
            total: building.documents_total,
          })}
        </p>
      ) : null}
      {notice === "add_embedding_key" ? (
        <p role="note" className="mt-2 text-sm text-amber-800">
          {t("noticeAddKey")}
        </p>
      ) : null}
      {notice === "platform_embedding_key" ? (
        <p role="note" className="mt-2 text-sm text-[#68647b]">
          {t("noticePlatformKey")}
        </p>
      ) : null}
      {canManage && options.length > 0 && !building ? (
        <div className="mt-4 flex flex-wrap items-end gap-3">
          <label className="text-sm text-[#2a2640]">
            <span className="block text-xs font-semibold">
              {t("selectLabel")}
            </span>
            <select
              value={choice}
              onChange={(event) => {
                setChoice(event.target.value);
                setConfirming(false);
              }}
              className="mt-1 rounded-lg border border-[#d7d4e8] px-3 py-2"
            >
              <option value="">{t("selectPlaceholder")}</option>
              {options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.provider} / {o.model}
                </option>
              ))}
            </select>
          </label>
          {selected && !confirming ? (
            <button
              type="button"
              onClick={() => setConfirming(true)}
              className="rounded-lg bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white"
            >
              {t("switch")}
            </button>
          ) : null}
        </div>
      ) : null}
      {selected && confirming ? (
        <div role="alertdialog" className="mt-3 text-sm text-[#2a2640]">
          <p>{t("confirm")}</p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              disabled={mutation.isPending}
              onClick={() =>
                mutation.mutate({
                  provider: selected.provider,
                  model: selected.model,
                })
              }
              className="rounded-lg bg-[#3525cd] px-4 py-2 font-semibold text-white disabled:opacity-60"
            >
              {t("confirmAction")}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded-lg border border-[#d7d4e8] px-4 py-2"
            >
              {t("cancel")}
            </button>
          </div>
        </div>
      ) : null}
      {mutation.isError ? (
        <p role="alert" className="mt-3 text-sm text-rose-700">
          {te(`errors.${modelKeyErrorKey(mutation.error)}`)}
        </p>
      ) : null}
    </article>
  );
}
