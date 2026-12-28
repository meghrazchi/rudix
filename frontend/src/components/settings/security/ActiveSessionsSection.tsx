"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  getSessions,
  revokeAllOtherSessions,
  revokeSession,
  type SecurityCapabilities,
  type SecuritySession,
} from "@/lib/api/security";

/** Devices signed in to the own account. */
export function ActiveSessionsSection({
  capabilities,
}: {
  capabilities: SecurityCapabilities;
}) {
  const t = useTranslations("adminSecurityPolicy");
  const [asking, setAsking] = useState<SecuritySession | "others" | null>(null);
  const sessionsQuery = useQuery({
    queryKey: queryKeys.security.sessions,
    queryFn: getSessions,
    enabled: capabilities.sessionsEnabled,
    retry: false,
  });
  const signOutMutation = useMutation<void, Error, SecuritySession | "others">({
    mutationFn: async (target) => {
      if (target === "others") await revokeAllOtherSessions();
      else await revokeSession(target.id);
    },
    onSuccess: () => {
      setAsking(null);
      void sessionsQuery.refetch();
    },
  });
  const ask = (target: SecuritySession | "others") => {
    signOutMutation.reset();
    setAsking(target);
  };
  const sessions = sessionsQuery.data ?? [];
  return (
    <Section
      title={t("sessions.title")}
      actions={
        capabilities.revokeAllSessionsEnabled && sessions.length > 1 ? (
          <Button onClick={() => ask("others")}>
            {t("sessions.signOutOthers")}
          </Button>
        ) : null
      }
    >
      {!capabilities.sessionsEnabled ? (
        <p className="text-app-ink-muted text-sm">{t("sessions.noData")}</p>
      ) : (
        <SectionState
          isLoading={sessionsQuery.isLoading}
          error={sessionsQuery.error}
          onRetry={() => void sessionsQuery.refetch()}
          isEmpty={sessions.length === 0}
          emptyTitle={t("sessions.empty")}
        >
          <ul className="border-app-border border-t text-sm">
            {sessions.map((session) => (
              <li
                key={session.id}
                className="border-app-border flex items-start justify-between gap-6 border-b py-3"
              >
                <div className="min-w-0">
                  <p className="text-app-ink break-words">{session.device}</p>
                  <p className="text-app-ink-subtle mt-0.5">
                    {session.location ? `${session.location}, ` : null}
                    <When value={session.last_active_at} />
                  </p>
                </div>
                {session.is_current ? (
                  <span className="text-app-ink-muted shrink-0">
                    {t("sessions.thisDevice")}
                  </span>
                ) : capabilities.revokeSessionEnabled ? (
                  <button
                    type="button"
                    onClick={() => ask(session)}
                    className="app-focus text-app-danger shrink-0 rounded font-medium hover:underline"
                  >
                    {t("sessions.signOut")}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </SectionState>
      )}
      {signOutMutation.isSuccess ? (
        <div className="mt-4">
          <Notice tone="success">{t("sessions.done")}</Notice>
        </div>
      ) : null}
      {asking ? (
        <ConfirmDialog
          open
          title={
            asking === "others"
              ? t("sessions.othersTitle")
              : t("sessions.oneTitle", { device: asking.device })
          }
          description={t("sessions.confirmText")}
          confirmLabel={t(
            asking === "others" ? "sessions.signOutOthers" : "sessions.signOut",
          )}
          pending={signOutMutation.isPending}
          error={
            signOutMutation.isError
              ? getApiErrorMessage(signOutMutation.error)
              : null
          }
          onConfirm={() => signOutMutation.mutate(asking)}
          onClose={() => setAsking(null)}
        />
      ) : null}
    </Section>
  );
}
