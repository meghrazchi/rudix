"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { formatMinorAmount } from "@/components/settings/billing/paymentFormat";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";
import type { SupportedLocale } from "@/i18n/routing";
import {
  changePlan,
  newIdempotencyKey,
  previewPlanChange,
  type BillingCatalogPlan,
  type BillingInterval,
  type BillingSubscriptionResponse,
} from "@/lib/api/billing";
import { getApiErrorMessage } from "@/lib/api/errors";
import { formatDate } from "@/lib/i18n-format";

/** Shows the proration preview, then changes the plan with one idempotency key. */
export function ChangePlanDialog({
  plan,
  interval,
  onClose,
  onChanged,
}: {
  plan: BillingCatalogPlan;
  interval: BillingInterval;
  onClose: () => void;
  onChanged: (result: BillingSubscriptionResponse) => void;
}) {
  const t = useTranslations("settings.billing.payments.change");
  const tUi = useTranslations("ui");
  const locale = useLocale() as SupportedLocale;
  // One key per dialog: a retry after a network error cannot change the plan twice.
  const [idempotencyKey] = useState(newIdempotencyKey);
  const body = { plan_key: plan.plan_key, interval };
  const { data: preview, isPending } = useQuery({
    queryKey: ["billing", "preview-change", plan.plan_key, interval],
    queryFn: () => previewPlanChange(body),
    retry: false,
    staleTime: 0,
  });
  const change = useMutation({
    mutationFn: () => changePlan(body, idempotencyKey),
    onSuccess: onChanged,
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title", { plan: plan.display_name })}
      footer={
        <>
          <Button onClick={onClose}>{tUi("cancel")}</Button>
          <Button
            variant="primary"
            data-overlay-autofocus="true"
            disabled={!preview}
            loading={change.isPending}
            onClick={() => change.mutate()}
          >
            {t("confirm")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {isPending ? (
          <LoadingState compact title={t("previewLoading")} />
        ) : preview ? (
          <>
            <FactList
              inDrawer
              facts={[
                {
                  label: t("prorationLabel"),
                  value: formatMinorAmount(
                    preview.proration_minor,
                    preview.currency,
                    locale,
                  ),
                },
                {
                  label: t("dueLabel"),
                  value: formatMinorAmount(
                    preview.amount_due_minor,
                    preview.currency,
                    locale,
                  ),
                },
              ]}
            />
            {preview.next_billing_at ? (
              <p className="text-app-ink-muted">
                {t("nextBilling", {
                  date: formatDate(preview.next_billing_at, locale),
                })}
              </p>
            ) : null}
          </>
        ) : (
          <p role="alert" className="text-app-danger">
            {t("previewFailed")}
          </p>
        )}
        {change.isError ? (
          <p role="alert" className="text-app-danger">
            {t("failed")} {getApiErrorMessage(change.error)}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
