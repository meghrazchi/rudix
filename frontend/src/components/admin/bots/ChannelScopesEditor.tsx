"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { LoadingState } from "@/components/states/LoadingState";
import {
  apiErrorCode,
  getBotChannelScopes,
  putBotChannelScopes,
  type BotChannelScope,
  type BotInstallationConfig,
} from "@/lib/api/bots";
import { isApiClientError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

import { AdminQueryError } from "./AdminQueryError";
import { AllowedScopesControl } from "./AllowedScopesControl";
import { CollectionPicker } from "./CollectionPicker";
import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  HELP_TEXT_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
  PRIMARY_BUTTON_CLASS,
  SECONDARY_BUTTON_CLASS,
} from "./styles";

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function parseDocumentIds(raw: string): string[] | null {
  const parts = raw
    .split(/[\s,]+/)
    .map((part) => part.trim())
    .filter(Boolean);
  if (parts.some((part) => !UUID_RE.test(part))) {
    return null;
  }
  return Array.from(new Set(parts));
}

function ChannelScopeForm({
  existingChannels,
  onAdd,
}: {
  existingChannels: string[];
  onAdd: (scope: BotChannelScope) => void;
}) {
  const t = useTranslations("adminBots.channelScopes");
  const [channelId, setChannelId] = useState("");
  const [label, setLabel] = useState("");
  const [collectionIds, setCollectionIds] = useState<string[]>([]);
  const [documentText, setDocumentText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = () => {
    const channel = channelId.trim();
    const documents = parseDocumentIds(documentText);
    if (!channel) {
      setError(t("errors.channelRequired"));
      return;
    }
    if (existingChannels.includes(channel)) {
      setError(t("errors.duplicateChannel"));
      return;
    }
    if (documents === null) {
      setError(t("errors.invalidDocumentIds"));
      return;
    }
    if (collectionIds.length === 0 && documents.length === 0) {
      setError(t("errors.targetRequired"));
      return;
    }
    onAdd({
      channel_id: channel,
      label: label.trim() || null,
      scope_label_id: null,
      collection_ids: collectionIds,
      document_ids: documents,
    });
    setChannelId("");
    setLabel("");
    setCollectionIds([]);
    setDocumentText("");
    setError(null);
  };

  return (
    <div className="space-y-3 rounded-xl border border-dashed border-[#d2cee6] p-4">
      <h3 className="text-sm font-semibold text-[#2a2640]">{t("addTitle")}</h3>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className={LABEL_CLASS}>
          {t("channelId")}
          <input
            className={INPUT_CLASS}
            value={channelId}
            onChange={(event) => setChannelId(event.target.value)}
          />
        </label>
        <label className={LABEL_CLASS}>
          {t("label")}
          <input
            className={INPUT_CLASS}
            value={label}
            onChange={(event) => setLabel(event.target.value)}
          />
        </label>
      </div>
      <div>
        <p className={LABEL_CLASS}>{t("collections")}</p>
        <CollectionPicker
          selectedIds={collectionIds}
          onChange={(ids) => setCollectionIds(ids)}
        />
      </div>
      <label className={LABEL_CLASS}>
        {t("documentIds")}
        <input
          className={INPUT_CLASS}
          value={documentText}
          onChange={(event) => setDocumentText(event.target.value)}
        />
        <span className={HELP_TEXT_CLASS}>{t("documentIdsHelp")}</span>
      </label>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      <button type="button" className={SECONDARY_BUTTON_CLASS} onClick={submit}>
        {t("add")}
      </button>
    </div>
  );
}

function ScopeEditorBody({
  installationId,
  initial,
}: {
  installationId: string;
  initial: BotInstallationConfig;
}) {
  const t = useTranslations("adminBots.channelScopes");
  const queryClient = useQueryClient();
  const [config, setConfig] = useState<BotInstallationConfig>(initial);
  const [dirty, setDirty] = useState(false);

  const update = (next: BotInstallationConfig) => {
    setConfig(next);
    setDirty(true);
  };

  const mutation = useMutation({
    mutationFn: () => putBotChannelScopes(installationId, config),
    onSuccess: async (saved) => {
      setConfig(saved.config);
      setDirty(false);
      queryClient.setQueryData(
        queryKeys.adminBots.channelScopes(installationId),
        saved,
      );
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminBots.installations,
      });
    },
  });

  const saveErrorCode = mutation.isError ? apiErrorCode(mutation.error) : null;
  const knownSaveError =
    isApiClientError(mutation.error) &&
    mutation.error.status === 422 &&
    (saveErrorCode === "unknown_collection" ||
      saveErrorCode === "unknown_document");

  return (
    <div className="space-y-4">
      {config.channel_scopes.length === 0 ? (
        <p className="text-sm text-[#68647b]">{t("empty")}</p>
      ) : (
        <ul className="divide-y divide-[#ece9f8]">
          {config.channel_scopes.map((scope) => (
            <li
              key={scope.channel_id}
              className="flex flex-wrap items-center gap-3 py-2"
            >
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-[#2a2640]">
                  {scope.label || scope.channel_id}
                </p>
                <p className="text-xs text-[#68647b]">
                  {t("summary", {
                    channel: scope.channel_id,
                    collections: scope.collection_ids.length,
                    documents: scope.document_ids.length,
                  })}
                </p>
              </div>
              <button
                type="button"
                className={SECONDARY_BUTTON_CLASS}
                aria-label={t("removeChannel", { channel: scope.channel_id })}
                onClick={() =>
                  update({
                    ...config,
                    channel_scopes: config.channel_scopes.filter(
                      (item) => item.channel_id !== scope.channel_id,
                    ),
                  })
                }
              >
                {t("remove")}
              </button>
            </li>
          ))}
        </ul>
      )}
      <ChannelScopeForm
        existingChannels={config.channel_scopes.map((s) => s.channel_id)}
        onAdd={(scope) =>
          update({
            ...config,
            channel_scopes: [...config.channel_scopes, scope],
          })
        }
      />
      <AllowedScopesControl
        allowedModes={config.allowed_scope_modes}
        requireChannelMapping={config.require_channel_mapping}
        onChange={({ allowedModes, requireChannelMapping }) =>
          update({
            ...config,
            allowed_scope_modes: allowedModes,
            require_channel_mapping: requireChannelMapping,
          })
        }
      />
      <div className="flex items-center gap-3">
        <button
          type="button"
          className={PRIMARY_BUTTON_CLASS}
          disabled={!dirty || mutation.isPending}
          onClick={() => mutation.mutate()}
        >
          {mutation.isPending ? t("saving") : t("save")}
        </button>
        {mutation.isSuccess && !dirty ? (
          <span role="status" className="text-sm text-emerald-700">
            {t("saved")}
          </span>
        ) : null}
      </div>
      {knownSaveError ? (
        <p role="alert" className="text-sm text-red-700">
          {t(`errors.${saveErrorCode}`)}
        </p>
      ) : mutation.isError ? (
        <AdminQueryError
          error={mutation.error}
          onRetry={() => mutation.mutate()}
        />
      ) : null}
    </div>
  );
}

export function ChannelScopesEditor({
  installationId,
}: {
  installationId: string;
}) {
  const t = useTranslations("adminBots.channelScopes");
  const query = useQuery({
    queryKey: queryKeys.adminBots.channelScopes(installationId),
    queryFn: () => getBotChannelScopes(installationId),
  });

  return (
    <section className={CARD_CLASS} aria-labelledby="bot-channel-scopes-title">
      <h2 id="bot-channel-scopes-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      <p className="mb-4 text-sm text-[#68647b]">{t("description")}</p>
      {query.isLoading ? (
        <LoadingState compact title={t("loading")} />
      ) : query.isError ? (
        <AdminQueryError
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : query.data ? (
        <ScopeEditorBody
          key={installationId}
          installationId={installationId}
          initial={query.data.config}
        />
      ) : null}
    </section>
  );
}
