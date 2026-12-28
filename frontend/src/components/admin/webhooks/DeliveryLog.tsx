"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { StateText, type StateTone } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { useEventName } from "@/components/admin/webhooks/events";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import {
  listWebhookDeliveries,
  type Webhook,
  type WebhookDelivery,
} from "@/lib/api/webhooks";

const TONES: Record<WebhookDelivery["status"], StateTone> = {
  delivered: "neutral",
  pending: "warning",
  failed: "danger",
};

/** The last deliveries of a webhook, newest first. */
export function DeliveryLog({
  webhook,
  onClose,
}: {
  webhook: Webhook;
  onClose: () => void;
}) {
  const t = useTranslations("adminWebhooks");
  const eventName = useEventName();
  const deliveriesQuery = useQuery({
    queryKey: queryKeys.admin.webhookDeliveries(webhook.id),
    queryFn: () => listWebhookDeliveries(webhook.id),
  });
  const deliveries = deliveriesQuery.data?.items ?? [];
  return (
    <Drawer
      open
      onClose={onClose}
      title={t("log.title", { name: webhook.name })}
      description={t("log.description")}
    >
      <SectionState
        isLoading={deliveriesQuery.isLoading}
        error={deliveriesQuery.error}
        onRetry={() => void deliveriesQuery.refetch()}
        isEmpty={deliveries.length === 0}
        emptyTitle={t("log.empty")}
      >
        <ul className="border-app-border border-t">
          {deliveries.map((delivery) => (
            <li key={delivery.id} className="border-app-border border-b py-3">
              <div className="flex items-baseline justify-between gap-4">
                <span className="text-app-ink font-medium">
                  {eventName(delivery.event_type)}
                </span>
                <span className="text-app-ink-subtle">
                  <When value={delivery.created_at} />
                </span>
              </div>
              <p className="text-app-ink-muted mt-1 flex flex-wrap gap-x-3">
                <StateText
                  tone={TONES[delivery.status]}
                  label={t(`log.${delivery.status}`)}
                />
                {delivery.http_status_code === null ? null : (
                  <span>HTTP {delivery.http_status_code}</span>
                )}
                <span>
                  {t("log.attempts", { count: delivery.attempt_count })}
                </span>
                {delivery.next_retry_at ? (
                  <span>
                    {t("log.nextRetry")} <When value={delivery.next_retry_at} />
                  </span>
                ) : null}
              </p>
              {delivery.error_message ? (
                <p className="text-app-danger mt-1 break-words">
                  {delivery.error_message}
                </p>
              ) : null}
              {delivery.response_body ? (
                <details className="mt-2">
                  <summary className="app-focus text-app-ink-muted cursor-pointer rounded">
                    {t("log.response")}
                  </summary>
                  <pre
                    dir="ltr"
                    className="text-app-ink-muted mt-2 text-start text-[13px] break-words whitespace-pre-wrap"
                  >
                    {delivery.response_body}
                  </pre>
                </details>
              ) : null}
            </li>
          ))}
        </ul>
      </SectionState>
    </Drawer>
  );
}
