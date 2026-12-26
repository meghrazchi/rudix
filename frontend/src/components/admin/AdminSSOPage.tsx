"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { CopyField } from "@/components/admin/kit/CopyField";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { CertificateStatus } from "@/components/admin/sso/CertificateStatus";
import { SSO_KEY, SsoForm } from "@/components/admin/sso/SsoForm";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { deleteSSOConfig, getSSOConfig, type SSOConfig } from "@/lib/api/sso";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { canViewAdminUsage } from "@/lib/dashboard";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

export function AdminSSOPage() {
  const t = useTranslations("adminSso");
  const role = useAuthSession().state.session?.role;
  const isAdmin = canViewAdminUsage(role);
  const isOwner = role === "owner";
  const [isEditing, setIsEditing] = useState(false);

  const configQuery = useQuery({
    queryKey: SSO_KEY,
    queryFn: getSSOConfig,
    enabled: isAdmin,
    retry: (count, error) => !isForbiddenError(error) && count < 2,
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
  return (
    <TabPage narrow description={t("description")}>
      <SectionState
        isLoading={configQuery.isLoading}
        error={configQuery.error}
        onRetry={() => void configQuery.refetch()}
      >
        {config && !isEditing ? (
          <SsoOverview
            config={config}
            isOwner={isOwner}
            onEdit={() => setIsEditing(true)}
          />
        ) : isOwner ? (
          <SsoForm config={config} onDone={() => setIsEditing(false)} />
        ) : (
          <p className="text-app-ink-muted text-sm">{t("notSetUp")}</p>
        )}
      </SectionState>
    </TabPage>
  );
}

function SsoOverview({
  config,
  isOwner,
  onEdit,
}: {
  config: SSOConfig;
  isOwner: boolean;
  onEdit: () => void;
}) {
  const t = useTranslations("adminSso");
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const [isRemoving, setIsRemoving] = useState(false);
  const removeMutation = useMutation({
    mutationFn: () => runWithStepUp(() => deleteSSOConfig()),
    onSuccess: () => queryClient.setQueryData(SSO_KEY, null),
  });
  const passed = config.last_test_result === "success";
  return (
    <div className="space-y-8">
      <Facts
        columns={3}
        items={[
          {
            label: t("fields.state"),
            value: t(config.enabled ? "statuses.enabled" : "statuses.disabled"),
          },
          { label: t("fields.emailDomain"), value: config.domain },
          {
            label: t("fields.ssoType"),
            value: config.sso_type === "saml" ? "SAML 2.0" : "OIDC",
          },
          ...(config.last_test_at
            ? [
                {
                  label: t("lastTest.label"),
                  value: (
                    <>
                      <StateText
                        tone={passed ? "neutral" : "danger"}
                        label={t(
                          passed ? "lastTest.success" : "lastTest.failure",
                        )}
                      />{" "}
                      <When value={config.last_test_at} />
                    </>
                  ),
                },
              ]
            : []),
        ]}
      />
      <CertificateStatus config={config} />
      <section aria-label={t("giveToIdp")} className="space-y-4">
        <h2 className="text-app-ink text-base font-semibold">
          {t("giveToIdp")}
        </h2>
        <CopyField label={t("fields.spEntityId")} value={config.sp_entity_id} />
        <CopyField label={t("fields.acsUrl")} value={config.sp_acs_url} />
      </section>
      <div className="border-app-border border-b">
        <Disclosure label={t("idpDetails")}>
          <Facts
            columns={1}
            items={[
              {
                label: t("fields.idpMetadataUrl"),
                value: config.idp_metadata_url ?? "-",
              },
              {
                label: t("fields.idpSsoUrl"),
                value: config.idp_sso_url ?? "-",
              },
              {
                label: t("fields.idpEntityId"),
                value: config.idp_entity_id ?? "-",
              },
            ]}
          />
          <p className="text-app-ink-muted mt-4 text-sm">
            {t("certificate.errorGuidance")}
          </p>
        </Disclosure>
      </div>
      {isOwner ? (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" onClick={onEdit}>
            {t("actions.edit")}
          </Button>
          <Button
            onClick={() => {
              removeMutation.reset();
              setIsRemoving(true);
            }}
          >
            {t("actions.remove")}
          </Button>
        </div>
      ) : null}
      {isRemoving ? (
        <ConfirmDialog
          open
          title={t("delete.title")}
          description={t("delete.description")}
          confirmLabel={t("delete.confirm")}
          typeToConfirm={config.domain}
          pending={removeMutation.isPending}
          error={
            removeMutation.isError &&
            !isStepUpCancelledError(removeMutation.error)
              ? getApiErrorMessage(removeMutation.error)
              : null
          }
          onConfirm={() => removeMutation.mutate()}
          onClose={() => setIsRemoving(false)}
        />
      ) : null}
    </div>
  );
}
