"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  type BillingSubscriptionInfo,
  type BillingSubscriptionResponse,
  cancelSubscription,
  newIdempotencyKey,
} from "@/lib/api/billing";
import { formatDate } from "@/components/settings/billing/billingShared";
import { BillingDialogFrame } from "@/components/settings/billing/BillingDialogFrame";

/** Confirms a cancel at the end of the current period. */
export function CancelSubscriptionDialog({
  subscription,
  onClose,
  onCanceled,
}: {
  subscription: BillingSubscriptionInfo;
  onClose: () => void;
  onCanceled: (result: BillingSubscriptionResponse) => void;
}) {
  const t = useTranslations("settings.billing.payments.cancelDialog");
  const [idempotencyKey] = useState(newIdempotencyKey);
  const mutation = useMutation({
    mutationFn: () => cancelSubscription(idempotencyKey),
    onSuccess: onCanceled,
  });

  return (
    <BillingDialogFrame
      title={t("title")}
      onClose={onClose}
      testId="cancel-subscription-dialog"
    >
      <p className="text-sm text-[#464555]">
        {subscription.current_period_end
          ? t("body", { date: formatDate(subscription.current_period_end) })
          : t("bodyNoDate")}
      </p>
      {mutation.isError && (
        <p role="alert" className="mt-3 text-sm text-red-700">
          {t("failed")} {getApiErrorMessage(mutation.error)}
        </p>
      )}
      <div className="mt-6 flex justify-end gap-2">
        <button
          type="button"
          data-overlay-autofocus="true"
          onClick={onClose}
          className="rounded-xl border border-[#d2cee6] px-4 py-2 text-sm font-semibold text-[#464555] hover:bg-[#f5f3ff]"
        >
          {t("keep")}
        </button>
        <button
          type="button"
          disabled={mutation.isPending}
          onClick={() => mutation.mutate()}
          className="rounded-xl bg-red-700 px-4 py-2 text-sm font-semibold text-white hover:bg-red-800 disabled:opacity-60"
        >
          {t("confirm")}
        </button>
      </div>
    </BillingDialogFrame>
  );
}
