"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Exceptions } from "@/components/admin/quotas/Exceptions";
import { LimitDrawer } from "@/components/admin/quotas/LimitDrawer";
import { LimitHistory } from "@/components/admin/quotas/LimitHistory";
import { LimitTable } from "@/components/admin/quotas/LimitTable";
import { StageLimitsEditor } from "@/components/admin/quotas/StageLimitsEditor";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import { Tabs } from "@/components/ui/Tabs";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  getAdminQuotaUsage,
  getQuotaPolicy,
  resetQuotaPolicy,
  type QuotaUsageItem,
} from "@/lib/api/quotas";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

const notSet = (error: unknown) =>
  isApiClientError(error) && error.status === 404;

/** How much the organization may use, and what it uses now. */
export function AdminQuotasPage() {
  const t = useTranslations("adminQuotas");
  const nav = useTranslations("nav.items.limits");
  const role = useAuthSession().state.session?.role;
  const allowed = canViewAdminUsage(role);
  const queryClient = useQueryClient();
  const [opened, setOpened] = useState<QuotaUsageItem | null>(null);
  const [resetting, setResetting] = useState(false);
  const usage = useQuery({
    queryKey: queryKeys.quotas.usage,
    queryFn: getAdminQuotaUsage,
    enabled: allowed,
  });
  const policy = useQuery({
    queryKey: queryKeys.quotas.policy,
    // 404: the organization has no limits of its own yet.
    queryFn: () =>
      getQuotaPolicy().catch((error: unknown) => {
        if (notSet(error)) return null;
        throw error;
      }),
    enabled: allowed,
  });
  const reset = useMutation({
    mutationFn: () => resetQuotaPolicy(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.quotas.all });
      setResetting(false);
    },
  });
  if (!allowed || isForbiddenError(usage.error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("access.restrictedTitle")}
          description={t("access.restrictedDescription")}
          requestId={extractRequestIdFromError(usage.error)}
        />
      </PageContainer>
    );
  }
  const items = usage.data?.quota_usage ?? [];
  const over = items.filter((item) => item.over_hard_limit).length;

  return (
    <PageContainer>
      <PageHeader
        title={nav("label")}
        description={nav("description")}
        actions={
          policy.data ? (
            <Button onClick={() => setResetting(true)}>
              {t("actions.resetDefaults")}
            </Button>
          ) : null
        }
      />
      <Tabs
        label={nav("label")}
        tabs={[
          {
            id: "limits",
            label: t("tabs.limits"),
            content: (
              <SectionState
                isLoading={usage.isPending}
                error={usage.error}
                onRetry={() => void usage.refetch()}
                isEmpty={items.length === 0}
                emptyTitle={t("empty")}
              >
                <p
                  className={
                    over > 0
                      ? "text-app-danger mb-4 text-base"
                      : "text-app-ink mb-4 text-base"
                  }
                >
                  {t("summary", { count: over })}
                </p>
                <LimitTable items={items} onOpen={setOpened} />
              </SectionState>
            ),
          },
          {
            id: "exceptions",
            label: t("overrides.title"),
            content: <Exceptions canEdit={role === "owner"} />,
          },
          {
            id: "steps",
            label: t("tabs.steps"),
            content: (
              <SectionState
                isLoading={policy.isPending}
                error={policy.error}
                onRetry={() => void policy.refetch()}
              >
                <StageLimitsEditor
                  key={JSON.stringify(policy.data?.stage_limits ?? null)}
                  stageLimits={policy.data?.stage_limits ?? null}
                  canEdit
                />
              </SectionState>
            ),
          },
          {
            id: "history",
            label: t("history.title"),
            content: <LimitHistory />,
          },
        ]}
      />
      {opened ? (
        <LimitDrawer item={opened} onClose={() => setOpened(null)} />
      ) : null}
      {resetting ? (
        <ConfirmDialog
          open
          title={t("reset.title")}
          description={t("reset.description")}
          confirmLabel={t("actions.resetDefaults")}
          pending={reset.isPending}
          error={reset.error ? getApiErrorMessage(reset.error) : null}
          onConfirm={() => reset.mutate()}
          onClose={() => setResetting(false)}
        />
      ) : null}
    </PageContainer>
  );
}
