"use client";

import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { safeSlackAuthorizeUrl, startSlackOAuth } from "@/lib/api/bots";

import { AdminQueryError } from "./AdminQueryError";
import { PRIMARY_BUTTON_CLASS } from "./styles";

type SlackConnectButtonProps = {
  /** Injected in tests; defaults to a full-page navigation. */
  navigate?: (url: string) => void;
};

function defaultNavigate(url: string) {
  window.location.assign(url);
}

export function SlackConnectButton({
  navigate = defaultNavigate,
}: SlackConnectButtonProps) {
  const t = useTranslations("adminBots.slack");
  const [unsafeUrl, setUnsafeUrl] = useState(false);
  const mutation = useMutation({
    mutationFn: startSlackOAuth,
    onSuccess: (result) => {
      const url = safeSlackAuthorizeUrl(result.authorization_url);
      if (!url) {
        setUnsafeUrl(true);
        return;
      }
      setUnsafeUrl(false);
      navigate(url);
    },
  });

  return (
    <div className="space-y-2">
      <button
        type="button"
        className={PRIMARY_BUTTON_CLASS}
        disabled={mutation.isPending}
        onClick={() => mutation.mutate()}
      >
        {mutation.isPending ? t("connecting") : t("connect")}
      </button>
      <p className="text-app-ink-muted text-[13px]">{t("help")}</p>
      {unsafeUrl ? (
        <p role="alert" className="text-app-danger text-sm">
          {t("unsafeUrl")}
        </p>
      ) : null}
      {mutation.isError ? (
        <AdminQueryError
          error={mutation.error}
          onRetry={() => mutation.mutate()}
        />
      ) : null}
    </div>
  );
}
