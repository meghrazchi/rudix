"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRef, useState } from "react";

import {
  disconnectBotInstallation,
  type BotInstallation,
} from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

import { AdminQueryError } from "./AdminQueryError";
import { DANGER_BUTTON_CLASS, SECONDARY_BUTTON_CLASS } from "./styles";

export function DisconnectDialog({
  installation,
}: {
  installation: BotInstallation;
}) {
  const t = useTranslations("adminBots.disconnect");
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  useOverlayFocus({
    isOpen: open,
    containerRef,
    onClose: () => setOpen(false),
  });
  const name = installation.display_name || installation.external_workspace_id;
  const mutation = useMutation({
    mutationFn: () => disconnectBotInstallation(installation.id),
    onSuccess: async () => {
      setOpen(false);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminBots.installations,
      });
    },
  });
  const disconnected =
    installation.status === "disabled" && !installation.credential.configured;

  return (
    <div>
      <button
        type="button"
        className={DANGER_BUTTON_CLASS}
        disabled={disconnected}
        onClick={() => setOpen(true)}
      >
        {disconnected ? t("disconnected") : t("open")}
      </button>
      {open ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="bot-disconnect-title"
          ref={containerRef}
          className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4"
        >
          <div className="bg-app-surface w-full max-w-md rounded-lg p-6">
            <h2
              id="bot-disconnect-title"
              className="text-app-ink mb-2 text-lg font-semibold"
            >
              {t("title", { name })}
            </h2>
            <p className="text-app-ink-muted mb-4 text-sm">
              {t("description")}
            </p>
            {mutation.isError ? (
              <div className="mb-3">
                <AdminQueryError
                  error={mutation.error}
                  onRetry={() => mutation.mutate()}
                />
              </div>
            ) : null}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                data-overlay-autofocus="true"
                className={SECONDARY_BUTTON_CLASS}
                onClick={() => setOpen(false)}
              >
                {t("cancel")}
              </button>
              <button
                type="button"
                className={DANGER_BUTTON_CLASS}
                disabled={mutation.isPending}
                onClick={() => mutation.mutate()}
              >
                {mutation.isPending ? t("working") : t("confirm")}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
