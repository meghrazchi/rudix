"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  apiErrorCode,
  putBotChannelScopes,
  type BotInstallationConfig,
} from "@/lib/api/bots";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

/** Saves channels and rules of a bot; the error is said in words. */
export function useSaveBotConfig(installationId: string, onSaved: () => void) {
  const t = useTranslations("adminBots.channels");
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (config: BotInstallationConfig) =>
      putBotChannelScopes(installationId, config),
    onSuccess: (saved) => {
      queryClient.setQueryData(
        queryKeys.adminBots.channelScopes(installationId),
        saved,
      );
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminBots.installations,
      });
      onSaved();
    },
  });
  const code = apiErrorCode(mutation.error);
  const errorText = !mutation.isError
    ? null
    : code === "unknown_collection" || code === "unknown_document"
      ? t(`errors.${code}`)
      : getApiErrorMessage(mutation.error);
  return { ...mutation, errorText };
}
