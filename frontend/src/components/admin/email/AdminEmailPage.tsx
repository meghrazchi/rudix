"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { DeliveryLog } from "@/components/admin/email/DeliveryLog";
import { SenderFacts } from "@/components/admin/email/SenderFacts";
import { TemplatePreview } from "@/components/admin/email/TemplatePreview";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import { Tabs } from "@/components/ui/Tabs";
import { getEmailStatus, listEmailTemplates } from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

const TestSendDialog = dynamic(
  () =>
    import("@/components/admin/email/TestSendDialog").then(
      (module) => module.TestSendDialog,
    ),
  { ssr: false },
);

/** Whether messages arrive, what was sent, and how the messages look. */
export function AdminEmailPage() {
  const t = useTranslations("adminEmail");
  const nav = useTranslations("nav.items.email");
  const { session } = useAuthSession().state;
  const allowed = canViewAdminUsage(session?.role);
  const [testing, setTesting] = useState(false);
  const status = useQuery({
    queryKey: queryKeys.adminEmail.status,
    queryFn: getEmailStatus,
    enabled: allowed,
  });
  const templates = useQuery({
    queryKey: queryKeys.adminEmail.templates,
    queryFn: listEmailTemplates,
    enabled: allowed,
  });
  if (!allowed || isForbiddenError(status.error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("states.forbiddenTitle")}
          description={t("states.forbiddenDescription")}
          requestId={extractRequestIdFromError(status.error)}
        />
      </PageContainer>
    );
  }
  const names = (templates.data?.items ?? []).map((item) => item.name);
  const problem =
    status.data &&
    (!status.data.enabled
      ? t("status.disabledNotice")
      : !status.data.provider_configured
        ? t("status.notConfiguredNotice")
        : null);

  return (
    <PageContainer>
      <PageHeader
        title={nav("label")}
        description={nav("description")}
        actions={
          <Button
            variant="primary"
            disabled={!status.data || names.length === 0}
            onClick={() => setTesting(true)}
          >
            {t("testSend.title")}
          </Button>
        }
      />
      {problem ? (
        <p role="note" className="text-app-danger text-base">
          {problem}
        </p>
      ) : null}
      <Tabs
        label={nav("label")}
        tabs={[
          {
            id: "sent",
            label: t("tabs.sent"),
            content: <DeliveryLog />,
          },
          {
            id: "sender",
            label: t("tabs.sender"),
            content: (
              <SectionState
                isLoading={status.isPending}
                error={status.error}
                onRetry={() => void status.refetch()}
              >
                {status.data ? <SenderFacts status={status.data} /> : null}
              </SectionState>
            ),
          },
          {
            id: "templates",
            label: t("tabs.templates"),
            content: (
              <SectionState
                isLoading={templates.isPending}
                error={templates.error}
                onRetry={() => void templates.refetch()}
                isEmpty={names.length === 0}
                emptyTitle={t("preview.none")}
              >
                <TemplatePreview templates={names} />
              </SectionState>
            ),
          },
        ]}
      />
      {testing && status.data && session ? (
        <TestSendDialog
          templates={names}
          restrictedToSelf={status.data.test_send_restricted_to_self}
          defaultRecipient={session.email ?? ""}
          onClose={() => setTesting(false)}
        />
      ) : null}
    </PageContainer>
  );
}
