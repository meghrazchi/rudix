"use client";

import { Button } from "@/components/ui/Button";
import { Users } from "lucide-react";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import {
  getSecurityCapabilities,
  getSessions,
  revokeSession,
  revokeAllOtherSessions,
} from "@/lib/api/security";
import { queryKeys } from "@/lib/api/query";
import {
  formatTimestamp,
  SectionHeader,
  DeploymentControlledBadge,
  SaveFeedback,
  type SaveState,
} from "@/components/settings/security/securityShared";

export function ActiveSessionsSection({
  capabilities,
}: {
  capabilities: ReturnType<typeof getSecurityCapabilities>;
}) {
  const t = useTranslations("settings.security");

  const sessionsQuery = useQuery({
    queryKey: queryKeys.security.sessions,
    queryFn: getSessions,
    enabled: capabilities.sessionsEnabled,
    retry: false,
  });

  const [revokeState, setRevokeState] = useState<SaveState>(null);
  const [revokingId, setRevokingId] = useState<string | null>(null);

  const revokeSessionMutation = useMutation({
    mutationFn: (sessionId: string) => revokeSession(sessionId),
    onSuccess: () => {
      void sessionsQuery.refetch();
      setRevokeState({ tone: "success", message: t("sessions.revoked") });
      setRevokingId(null);
    },
    onError: (error) => {
      setRevokeState({ tone: "error", message: getApiErrorMessage(error) });
      setRevokingId(null);
    },
  });

  const revokeAllMutation = useMutation({
    mutationFn: revokeAllOtherSessions,
    onSuccess: () => {
      void sessionsQuery.refetch();
      setRevokeState({
        tone: "success",
        message: t("sessions.allRevoked"),
      });
    },
    onError: (error) => {
      setRevokeState({ tone: "error", message: getApiErrorMessage(error) });
    },
  });

  function handleRevokeSession(sessionId: string, device: string): void {
    const confirmed = window.confirm(
      `Revoke session for "${device}"? That device will be signed out immediately.`,
    );
    if (!confirmed) return;
    setRevokeState(null);
    setRevokingId(sessionId);
    revokeSessionMutation.mutate(sessionId);
  }

  function handleRevokeAll(): void {
    const confirmed = window.confirm(
      "Revoke all other active sessions? Every device except the current one will be signed out immediately.",
    );
    if (!confirmed) return;
    setRevokeState(null);
    revokeAllMutation.mutate();
  }

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="Active sessions section"
    >
      <SectionHeader
        icon={Users}
        title={t("sessions.title")}
        badge={
          !capabilities.sessionsEnabled && (
            <DeploymentControlledBadge label={t("deploymentControlled")} />
          )
        }
      />

      {!capabilities.sessionsEnabled ? (
        <p className="text-app-ink-muted text-sm">
          {t("sessions.unavailable")}
        </p>
      ) : sessionsQuery.isLoading ? (
        <LoadingState compact title={t("sessions.loading")} />
      ) : sessionsQuery.isError ? (
        isApiClientError(sessionsQuery.error) &&
        sessionsQuery.error.status === 429 ? (
          <RateLimitState
            compact
            onRetry={() => {
              void sessionsQuery.refetch();
            }}
          />
        ) : isApiClientError(sessionsQuery.error) &&
          sessionsQuery.error.status === 403 ? (
          <ForbiddenState
            compact
            title={t("sessions.restrictedTitle")}
            description={t("sessions.restrictedDesc")}
            backHref="/dashboard"
            backLabel={t("backToDashboard")}
          />
        ) : (
          <ErrorState
            compact
            error={sessionsQuery.error}
            description={getApiErrorMessage(sessionsQuery.error)}
            onRetry={() => {
              void sessionsQuery.refetch();
            }}
          />
        )
      ) : (
        <>
          <div className="border-app-border overflow-x-auto rounded-lg border">
            <table className="w-full text-start text-sm">
              <thead className="bg-app-subtle text-app-ink text-[13px] font-semibold">
                <tr>
                  <th className="px-4 py-3">{t("sessions.device")}</th>
                  <th className="px-4 py-3">{t("sessions.location")}</th>
                  <th className="px-4 py-3">{t("sessions.lastActive")}</th>
                  <th className="px-4 py-3 text-end">{t("sessions.action")}</th>
                </tr>
              </thead>
              <tbody className="divide-app-border divide-y">
                {(sessionsQuery.data ?? []).length === 0 && (
                  <tr>
                    <td
                      colSpan={4}
                      className="text-app-ink-muted px-4 py-4 text-center text-sm"
                    >
                      {t("sessions.noSessions")}
                    </td>
                  </tr>
                )}
                {(sessionsQuery.data ?? []).map((s) => (
                  <tr
                    key={s.id}
                    className="hover:bg-app-subtle transition-colors"
                  >
                    <td className="px-4 py-3">
                      <span className="text-app-ink font-semibold">
                        {s.device}
                      </span>
                      {s.is_current && (
                        <span className="text-app-ink-muted ms-2 text-[13px] font-semibold">
                          {t("sessions.current")}
                        </span>
                      )}
                    </td>
                    <td className="text-app-ink px-4 py-3">
                      {s.location ?? t("sessions.unknown")}
                    </td>
                    <td className="text-app-ink px-4 py-3">
                      {formatTimestamp(s.last_active_at)}
                    </td>
                    <td className="px-4 py-3 text-end">
                      {s.is_current ? (
                        <span className="text-app-ink-muted text-[13px]">
                          {t("sessions.thisDevice")}
                        </span>
                      ) : capabilities.revokeSessionEnabled ? (
                        <button
                          type="button"
                          disabled={
                            revokingId === s.id ||
                            revokeSessionMutation.isPending
                          }
                          onClick={() => handleRevokeSession(s.id, s.device)}
                          className="app-focus text-app-ink-muted hover:text-app-danger rounded text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          {revokingId === s.id
                            ? t("sessions.revoking")
                            : t("sessions.revoke")}
                        </button>
                      ) : (
                        <span className="text-app-ink-muted text-[13px]">
                          —
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {capabilities.revokeAllSessionsEnabled &&
            (sessionsQuery.data?.length ?? 0) > 1 && (
              <div className="mt-4 flex items-center justify-between gap-4">
                <SaveFeedback state={revokeState} />
                <Button
                  disabled={
                    revokeAllMutation.isPending ||
                    revokeSessionMutation.isPending
                  }
                  onClick={handleRevokeAll}
                  className="text-app-danger ms-auto"
                >
                  {revokeAllMutation.isPending
                    ? t("sessions.revokingAll")
                    : t("sessions.revokeAll")}
                </Button>
              </div>
            )}

          {revokeState && !capabilities.revokeAllSessionsEnabled && (
            <div className="mt-3">
              <SaveFeedback state={revokeState} />
            </div>
          )}
        </>
      )}
    </section>
  );
}
