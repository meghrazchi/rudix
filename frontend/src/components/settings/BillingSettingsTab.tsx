"use client";

import { ExternalLink } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Section } from "@/components/admin/insights/Section";
import { ContactSection } from "@/components/settings/billing/ContactSection";
import { InvoiceSection } from "@/components/settings/billing/InvoiceSection";
import {
  LimitsSection,
  PlanLimits,
} from "@/components/settings/billing/LimitsSection";
import { PaymentsSection } from "@/components/settings/billing/PaymentsSection";
import { PlanSection } from "@/components/settings/billing/PlanSection";
import { UsageSection } from "@/components/settings/billing/UsageSection";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button, buttonClass } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import {
  getBillingCapabilities,
  getBillingPlanInfo,
  getBillingSubscription,
} from "@/lib/api/billing";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { publicEnv } from "@/lib/public-env";
import { useAuthSession } from "@/lib/use-auth-session";
import { usePermissions } from "@/lib/use-permissions";

/** Payments, plan, limits, usage, invoices and the billing contact. */
export function BillingSettingsTab() {
  const t = useTranslations("settings.billing");
  const tNav = useTranslations("nav.items.billing");
  const { hasPermission } = usePermissions();
  // Owners and admins have a page for usage; these figures would repeat it.
  const hasUsagePage = canViewAdminUsage(useAuthSession().state.session?.role);
  const canManage = hasPermission("billing:manage");
  const canView = canManage || hasPermission("billing:view");
  const capabilities = getBillingCapabilities();
  const portalUrl = publicEnv(
    "NEXT_PUBLIC_SETTINGS_BILLING_URL",
    process.env.NEXT_PUBLIC_SETTINGS_BILLING_URL,
  )?.trim();

  const subscription = useQuery({
    queryKey: queryKeys.billing.subscription,
    queryFn: getBillingSubscription,
    enabled: canView,
    retry: false,
  });
  const plan = useQuery({
    queryKey: queryKeys.billing.plan,
    queryFn: getBillingPlanInfo,
    enabled: capabilities.planEnabled && canView,
    retry: false,
  });

  if (!canView) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("restricted")}
          description={t("restrictedDesc")}
        />
      </PageContainer>
    );
  }
  const withoutProvider = subscription.data?.payments_enabled === false;
  const nothingToShow =
    !capabilities.planEnabled &&
    !capabilities.usageEnabled &&
    !capabilities.quotasEnabled &&
    !capabilities.invoicesEnabled &&
    !capabilities.billingContactEnabled;
  return (
    <PageContainer>
      <PageHeader
        title={tNav("label")}
        description={tNav("description")}
        actions={
          portalUrl ? (
            <a
              href={portalUrl}
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClass()}
            >
              <ExternalLink aria-hidden="true" className="h-4 w-4" />
              {t("openPortal")}
            </a>
          ) : null
        }
      />
      <div className="space-y-10">
        <PaymentsSection canManage={canManage} />
        {nothingToShow ? (
          <p className="text-app-ink-muted text-sm">
            {portalUrl ? t("inPortal") : t("notHere")}
          </p>
        ) : null}
        {capabilities.planEnabled ? (
          <PlanSection query={plan} withoutProvider={withoutProvider} />
        ) : null}
        {capabilities.quotasEnabled ? (
          <LimitsSection />
        ) : plan.data ? (
          <PlanLimits plan={plan.data} />
        ) : null}
        {!capabilities.usageEnabled ? null : hasUsagePage ? (
          <Section
            title={t("usage.title")}
            description={t("usage.elsewhere")}
            actions={
              <Button href="/admin/insights/usage">{t("usage.open")}</Button>
            }
          />
        ) : (
          <UsageSection />
        )}
        {capabilities.invoicesEnabled ? (
          <InvoiceSection estimated={withoutProvider} />
        ) : null}
        {capabilities.billingContactEnabled ? (
          <ContactSection withoutProvider={withoutProvider} />
        ) : null}
      </div>
    </PageContainer>
  );
}
