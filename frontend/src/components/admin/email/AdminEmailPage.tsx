"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminQueryError } from "@/components/admin/bots/AdminQueryError";
import { CARD_CLASS } from "@/components/admin/bots/styles";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getEmailStatus, listEmailTemplates } from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

import { DeliveryLogTable } from "./DeliveryLogTable";
import { StatusCard } from "./StatusCard";
import { TemplatePreview } from "./TemplatePreview";
import { TestSendForm } from "./TestSendForm";

export function AdminEmailPage() {
  const t = useTranslations("adminEmail");
  const { state } = useAuthSession();
  const isAdmin = canViewAdminUsage(state.session?.role);

  const statusQuery = useQuery({
    queryKey: queryKeys.adminEmail.status,
    queryFn: getEmailStatus,
    enabled: isAdmin,
  });
  const templatesQuery = useQuery({
    queryKey: queryKeys.adminEmail.templates,
    queryFn: listEmailTemplates,
    enabled: isAdmin,
  });

  if (!isAdmin) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("states.forbiddenTitle")}
          description={t("states.forbiddenDescription")}
          compact={false}
        />
      </section>
    );
  }

  const templates = (templatesQuery.data?.items ?? []).map((item) => item.name);
  const status = statusQuery.data;

  return (
    <section className="space-y-6 px-4 py-5 lg:px-8 lg:py-8">
      <header className={CARD_CLASS}>
        <p className="mb-1 text-xs font-bold tracking-[0.18em] text-[#5d58a8] uppercase">
          {t("header.eyebrow")}
        </p>
        <h1 className="mb-2 text-2xl font-extrabold text-[#2a2640] lg:text-3xl">
          {t("header.title")}
        </h1>
        <p className="max-w-3xl text-sm text-[#68647b]">
          {t("header.description")}
        </p>
      </header>

      {statusQuery.isLoading || templatesQuery.isLoading ? (
        <LoadingState compact title={t("states.loading")} />
      ) : statusQuery.isError || templatesQuery.isError ? (
        <AdminQueryError
          compact={false}
          error={statusQuery.error ?? templatesQuery.error}
          onRetry={() => {
            void statusQuery.refetch();
            void templatesQuery.refetch();
          }}
        />
      ) : status ? (
        <>
          <StatusCard status={status} />
          <TestSendForm
            templates={templates}
            restrictedToSelf={status.test_send_restricted_to_self}
            defaultRecipient={state.session?.email ?? ""}
          />
          <DeliveryLogTable />
          <TemplatePreview templates={templates} />
        </>
      ) : null}
    </section>
  );
}
