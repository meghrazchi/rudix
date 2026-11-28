"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  type BillingCatalogPlan,
  type BillingInterval,
  type BillingSubscriptionResponse,
  changePlan,
  newIdempotencyKey,
  previewPlanChange,
} from "@/lib/api/billing";
import { formatDate } from "@/components/settings/billing/billingShared";
import { BillingDialogFrame } from "@/components/settings/billing/BillingDialogFrame";
import { formatMinorAmount } from "@/components/settings/billing/paymentFormat";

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
  // One key per dialog: a retry after a network error cannot change the plan twice.
  const [idempotencyKey] = useState(newIdempotencyKey);
  const body = { plan_key: plan.plan_key, interval };

  const previewQuery = useQuery({
    queryKey: ["billing", "preview-change", plan.plan_key, interval],
    queryFn: () => previewPlanChange(body),
    retry: false,
    staleTime: 0,
  });
  const mutation = useMutation({
    mutationFn: () => changePlan(body, idempotencyKey),
    onSuccess: onChanged,
  });
  const preview = previewQuery.data;

  return (
    <BillingDialogFrame
      title={t("title", { plan: plan.display_name })}
      onClose={onClose}
      testId="change-plan-dialog"
    >
      {previewQuery.isLoading ? (
        <p className="text-sm text-[#5c5871]">{t("previewLoading")}</p>
      ) : previewQuery.isError || !preview ? (
        <p role="alert" className="text-sm text-red-700">
          {t("previewFailed")}
        </p>
      ) : (
        <dl className="space-y-2" data-testid="proration-preview">
          <div className="flex justify-between gap-4">
            <dt className="text-sm text-[#5c5871]">{t("prorationLabel")}</dt>
            <dd className="text-sm font-semibold text-[#1b1b24]">
              {formatMinorAmount(preview.proration_minor, preview.currency)}
            </dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="text-sm text-[#5c5871]">{t("dueLabel")}</dt>
            <dd className="text-sm font-semibold text-[#1b1b24]">
              {formatMinorAmount(preview.amount_due_minor, preview.currency)}
            </dd>
          </div>
          {preview.next_billing_at && (
            <p className="text-xs text-[#777587]">
              {t("nextBilling", { date: formatDate(preview.next_billing_at) })}
            </p>
          )}
        </dl>
      )}
      {mutation.isError && (
        <p role="alert" className="mt-3 text-sm text-red-700">
          {t("failed")} {getApiErrorMessage(mutation.error)}
        </p>
      )}
      <div className="mt-6 flex justify-end gap-2">
        <button
          type="button"
          onClick={onClose}
          className="rounded-xl border border-[#d2cee6] px-4 py-2 text-sm font-semibold text-[#464555] hover:bg-[#f5f3ff]"
        >
          {t("close")}
        </button>
        <button
          type="button"
          data-overlay-autofocus="true"
          disabled={!preview || mutation.isPending}
          onClick={() => mutation.mutate()}
          className="rounded-xl bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white hover:bg-[#2b1fa8] disabled:opacity-60"
        >
          {mutation.isPending ? t("confirming") : t("confirm")}
        </button>
      </div>
    </BillingDialogFrame>
  );
}
