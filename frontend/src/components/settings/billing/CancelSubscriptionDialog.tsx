"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";
import type { SupportedLocale } from "@/i18n/routing";
import {
  cancelSubscription,
  newIdempotencyKey,
  type BillingSubscriptionInfo,
  type BillingSubscriptionResponse,
} from "@/lib/api/billing";
import { getApiErrorMessage } from "@/lib/api/errors";
import { formatDate } from "@/lib/i18n-format";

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
  const locale = useLocale() as SupportedLocale;
  const [idempotencyKey] = useState(newIdempotencyKey);
  const cancel = useMutation({
    mutationFn: () => cancelSubscription(idempotencyKey),
    onSuccess: onCanceled,
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={
        subscription.current_period_end
          ? t("body", {
              date: formatDate(subscription.current_period_end, locale),
            })
          : t("bodyNoDate")
      }
      footer={
        <>
          <Button data-overlay-autofocus="true" onClick={onClose}>
            {t("keep")}
          </Button>
          <Button
            variant="danger"
            loading={cancel.isPending}
            onClick={() => cancel.mutate()}
          >
            {t("confirm")}
          </Button>
        </>
      }
    >
      {cancel.isError ? (
        <p role="alert" className="text-app-danger">
          {t("failed")} {getApiErrorMessage(cancel.error)}
        </p>
      ) : null}
    </Dialog>
  );
}
