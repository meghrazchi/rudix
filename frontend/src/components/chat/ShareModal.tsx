"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createChatShare,
  listChatShares,
  revokeChatShare,
  type ChatShareResponse,
} from "@/lib/api/shares";
import { getApiErrorMessage } from "@/lib/api/errors";

type Props = {
  sessionId: string;
  sessionTitle: string | null | undefined;
  onClose: () => void;
};

type ExpiryOption = "never" | "24h" | "7d" | "30d";

const EXPIRY_OPTIONS: {
  value: ExpiryOption;
  hours: number | null;
}[] = [
  { value: "never", hours: null },
  { value: "24h", hours: 24 },
  { value: "7d", hours: 168 },
  { value: "30d", hours: 720 },
];

function buildShareUrl(token: string): string {
  if (typeof window === "undefined") return "";
  return `${window.location.origin}/chat/shared/${encodeURIComponent(token)}`;
}

function formatExpiry(expiresAt: string | null, never: string): string {
  if (!expiresAt) return never;
  try {
    return new Date(expiresAt).toLocaleString();
  } catch {
    return expiresAt;
  }
}

export function ShareModal({ sessionId, sessionTitle, onClose }: Props) {
  const t = useTranslations("chat.share");
  const queryClient = useQueryClient();
  const overlayRef = useRef<HTMLDivElement>(null);
  const [selectedExpiry, setSelectedExpiry] = useState<ExpiryOption>("never");
  const [copiedShareId, setCopiedShareId] = useState<string | null>(null);

  const sharesQuery = useQuery({
    queryKey: ["chat", "shares", sessionId],
    queryFn: () => listChatShares(sessionId),
  });

  const createMutation = useMutation({
    mutationFn: () => {
      const option = EXPIRY_OPTIONS.find((o) => o.value === selectedExpiry);
      return createChatShare(sessionId, {
        expires_in_hours: option?.hours ?? undefined,
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["chat", "shares", sessionId],
      });
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (shareId: string) => revokeChatShare(sessionId, shareId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["chat", "shares", sessionId],
      });
    },
  });

  const handleCopy = useCallback(async (share: ChatShareResponse) => {
    try {
      await navigator.clipboard.writeText(buildShareUrl(share.token));
      setCopiedShareId(share.share_id);
      setTimeout(() => setCopiedShareId(null), 2000);
    } catch {
      // clipboard unavailable — ignore
    }
  }, []);

  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [onClose]);

  const shares = sharesQuery.data?.items ?? [];
  const displayTitle = sessionTitle?.trim() || t("sessionModal.untitled");

  return (
    <div
      ref={overlayRef}
      role="dialog"
      aria-modal="true"
      aria-label={t("sessionModal.title")}
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4"
      onClick={(e) => {
        if (e.target === overlayRef.current) onClose();
      }}
    >
      <div className="border-app-border bg-app-surface w-full max-w-lg rounded-lg border">
        {/* Header */}
        <div className="border-app-border flex items-center justify-between border-b px-5 py-4">
          <div>
            <h2 className="text-app-ink text-base font-semibold">
              {t("sessionModal.title")}
            </h2>
            <p className="text-app-ink-muted mt-0.5 truncate text-xs">
              {displayTitle}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("close")}
            className="text-app-ink-muted hover:bg-app-subtle hover:text-app-ink rounded-lg p-1"
          >
            <span
              className="material-symbols-outlined text-[20px]"
              aria-hidden="true"
            >
              close
            </span>
          </button>
        </div>

        {/* Body */}
        <div className="space-y-4 px-5 py-4">
          <div className="border-app-warning bg-app-warning-soft text-app-warning rounded-lg border px-3 py-2 text-xs">
            <span
              className="material-symbols-outlined me-1 align-middle text-[14px]"
              aria-hidden="true"
            >
              lock
            </span>
            {t("sessionModal.notice")}
          </div>

          {/* Create new share */}
          <div className="space-y-2">
            <p className="text-app-ink text-xs font-semibold">
              {t("createLink")}
            </p>
            <div className="flex items-center gap-2">
              <label
                htmlFor="share-expiry"
                className="text-app-ink-muted shrink-0 text-xs"
              >
                {t("expiresLabel")}
              </label>
              <select
                id="share-expiry"
                value={selectedExpiry}
                onChange={(e) =>
                  setSelectedExpiry(e.target.value as ExpiryOption)
                }
                className="border-app-border-control bg-app-surface text-app-ink focus:ring-app-accent/20 rounded border px-2 py-1 text-xs outline-none focus:ring-2"
              >
                {EXPIRY_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {t(`expiry.${opt.value}`)}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={createMutation.isPending}
                onClick={() => createMutation.mutate()}
                className="bg-app-accent text-app-on-accent hover:bg-app-accent-hover rounded-lg px-3 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60"
              >
                {createMutation.isPending ? t("creating") : t("generate")}
              </button>
            </div>
            {createMutation.isError ? (
              <p className="text-app-danger text-xs">
                {getApiErrorMessage(createMutation.error)}
              </p>
            ) : null}
          </div>

          {/* Active shares */}
          {sharesQuery.isLoading ? (
            <p className="text-app-ink-muted text-xs">{t("loadingLinks")}</p>
          ) : sharesQuery.isError ? (
            <p className="text-app-danger text-xs">
              {getApiErrorMessage(sharesQuery.error)}
            </p>
          ) : shares.length > 0 ? (
            <div className="space-y-2">
              <p className="text-app-ink text-xs font-semibold">
                {t("activeLinks")}
              </p>
              <ul className="space-y-2">
                {shares.map((share) => (
                  <li
                    key={share.share_id}
                    className="border-app-border bg-app-surface flex items-center gap-2 rounded-lg border px-3 py-2"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="text-app-accent truncate font-mono text-xs">
                        {buildShareUrl(share.token)}
                      </p>
                      <p className="text-app-ink-muted mt-0.5 text-xs">
                        {t("expiresValue", {
                          value: formatExpiry(
                            share.expires_at,
                            t("expiry.never"),
                          ),
                        })}
                      </p>
                    </div>
                    <button
                      type="button"
                      aria-label={t("copyLink")}
                      onClick={() => void handleCopy(share)}
                      className="text-app-ink-muted hover:bg-app-subtle hover:text-app-accent shrink-0 rounded p-1"
                    >
                      <span
                        className="material-symbols-outlined text-[16px]"
                        aria-hidden="true"
                      >
                        {copiedShareId === share.share_id
                          ? "check"
                          : "content_copy"}
                      </span>
                    </button>
                    <button
                      type="button"
                      aria-label={t("revokeLink")}
                      disabled={revokeMutation.isPending}
                      onClick={() => revokeMutation.mutate(share.share_id)}
                      className="text-app-ink-muted hover:bg-app-danger-soft hover:text-app-danger shrink-0 rounded p-1 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <span
                        className="material-symbols-outlined text-[16px]"
                        aria-hidden="true"
                      >
                        link_off
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="text-app-ink-muted text-xs">
              {t("sessionModal.noActive")}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
