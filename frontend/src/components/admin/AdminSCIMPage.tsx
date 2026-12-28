"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { CopyField } from "@/components/admin/kit/CopyField";
import { Notice } from "@/components/admin/kit/Notice";
import { SecretDialog } from "@/components/admin/kit/SecretDialog";
import { Facts, Section } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import { DomainsSection } from "@/components/admin/scim/DomainsSection";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  disableSCIM,
  enableSCIM,
  getSCIMConfig,
  rotateSCIMToken,
  type SCIMConfig,
} from "@/lib/api/scim";
import { canViewAdminUsage } from "@/lib/dashboard";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

const SCIM_KEY = ["scim-config"] as const;
type Task = "enable" | "rotate" | "disable";

export function AdminSCIMPage() {
  const t = useTranslations("adminScim");
  const role = useAuthSession().state.session?.role;
  const isAdmin = canViewAdminUsage(role);
  const isOwner = role === "owner";
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState<"rotate" | "disable" | null>(null);
  // Only while the dialog is open.
  const [secret, setSecret] = useState<string | null>(null);

  const configQuery = useQuery({
    queryKey: SCIM_KEY,
    queryFn: getSCIMConfig,
    enabled: isAdmin,
    retry: (count, error) => !isForbiddenError(error) && count < 2,
  });
  const taskMutation = useMutation({
    mutationFn: async (task: Task) => {
      if (task === "enable") return enableSCIM();
      if (task === "rotate") return rotateSCIMToken();
      await disableSCIM();
      return null;
    },
    onSuccess: (enabled) => {
      queryClient.setQueryData(SCIM_KEY, enabled?.config ?? null);
      setAsking(null);
      setSecret(enabled?.bearer_token ?? null);
    },
    // The answer holds the token, so it must not stay in the cache.
    gcTime: 0,
  });

  if (!isAdmin || isForbiddenError(configQuery.error)) {
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.permissionRequired")}
      />
    );
  }

  const config = configQuery.data ?? null;
  const ask = (task: "rotate" | "disable") => {
    taskMutation.reset();
    setAsking(task);
  };
  const error = taskMutation.isError
    ? getApiErrorMessage(taskMutation.error)
    : null;
  return (
    <TabPage narrow>
      <div className="space-y-12">
        <Section
          title={t("provisioning.title")}
          description={t("provisioning.description")}
        >
          <SectionState
            isLoading={configQuery.isLoading}
            error={configQuery.error}
            onRetry={() => void configQuery.refetch()}
          >
            <div className="space-y-5">
              {config ? (
                <ScimOverview config={config} />
              ) : isOwner ? null : (
                <p className="text-app-ink-muted text-sm">
                  {t("errors.ownerOnly")}
                </p>
              )}
              <p
                data-testid="scim-support-note"
                className="text-app-ink-subtle text-sm"
              >
                {t("support.body")}
              </p>
              {error && !asking ? <Notice tone="danger">{error}</Notice> : null}
              {!isOwner ? null : config ? (
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => ask("rotate")}>
                    {t("actions.rotateToken")}
                  </Button>
                  <Button onClick={() => ask("disable")}>
                    {t("actions.disableScim")}
                  </Button>
                </div>
              ) : (
                <Button
                  variant="primary"
                  onClick={() => taskMutation.mutate("enable")}
                  loading={taskMutation.isPending}
                >
                  {t("actions.enableScim")}
                </Button>
              )}
            </div>
          </SectionState>
        </Section>
        <DomainsSection isOwner={isOwner} />
      </div>

      {asking ? (
        <ConfirmDialog
          open
          title={t(`${asking}.title`)}
          description={t(`${asking}.description`)}
          confirmLabel={t(
            asking === "rotate" ? "actions.rotateToken" : "actions.disableScim",
          )}
          pending={taskMutation.isPending}
          error={error}
          onConfirm={() => taskMutation.mutate(asking)}
          onClose={() => {
            setAsking(null);
            taskMutation.reset();
          }}
        />
      ) : null}
      <SecretDialog
        title={t("token.title")}
        label={t("token.label")}
        secret={secret}
        onDone={() => {
          setSecret(null);
          taskMutation.reset();
        }}
      >
        <p className="text-app-ink-muted">{t("token.instructions")}</p>
      </SecretDialog>
    </TabPage>
  );
}

function ScimOverview({ config }: { config: SCIMConfig }) {
  const t = useTranslations("adminScim");
  return (
    <>
      <CopyField label={t("fields.baseUrl")} value={config.scim_base_url} />
      <Facts
        columns={3}
        items={[
          {
            label: t("fields.tokenHint"),
            value: <span dir="ltr">…{config.token_hint}</span>,
          },
          {
            label: t("stats.provisioned"),
            value: config.provisioned_count,
          },
          {
            label: t("stats.deprovisioned"),
            value: config.deprovisioned_count,
          },
          {
            label: t("sync.lastSync"),
            value: <When value={config.last_sync_at} empty={t("sync.never")} />,
          },
        ]}
      />
      {config.last_sync_error ? (
        <Notice tone="danger">
          {t("sync.error")}: {config.last_sync_error}
        </Notice>
      ) : null}
    </>
  );
}
