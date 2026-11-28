"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { AdminQueryError } from "@/components/admin/bots/AdminQueryError";
import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
  SECONDARY_BUTTON_CLASS,
} from "@/components/admin/bots/styles";
import { EmptyState } from "@/components/states/EmptyState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  EMAIL_DELIVERY_STATUSES,
  listEmailDeliveryLogs,
  type EmailDeliveryLogFilters,
  type EmailEventType,
} from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";

export const DELIVERY_LOG_PAGE_SIZE = 25;

const EVENT_TYPES: readonly EmailEventType[] = [
  "invite_received",
  "upload_failed",
  "upload_indexed",
  "connector_sync_failed",
  "billing_warning",
  "quota_warning",
  "security_alert",
  "onboarding_reminder",
  "email_verification",
  "password_reset",
];

type Draft = Omit<EmailDeliveryLogFilters, "limit" | "offset">;

const EMPTY_DRAFT: Draft = {
  status: "",
  event_type: "",
  recipient: "",
  from: "",
  to: "",
};

export function DeliveryLogTable() {
  const t = useTranslations("adminEmail.logs");
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [applied, setApplied] = useState<Draft>(EMPTY_DRAFT);
  const [offset, setOffset] = useState(0);
  const filters: EmailDeliveryLogFilters = {
    ...applied,
    limit: DELIVERY_LOG_PAGE_SIZE,
    offset,
  };
  const query = useQuery({
    queryKey: queryKeys.adminEmail.deliveryLogs(filters),
    queryFn: () => listEmailDeliveryLogs(filters),
    placeholderData: keepPreviousData,
  });
  const items = query.data?.items ?? [];
  const total = query.data?.total ?? 0;
  const hasFilters = Object.values(applied).some(Boolean);

  const setField = (field: keyof Draft, value: string) =>
    setDraft((current) => ({ ...current, [field]: value }));

  return (
    <section className={CARD_CLASS} aria-labelledby="email-logs-title">
      <h2 id="email-logs-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      <form
        aria-label={t("filters")}
        className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-6 lg:items-end"
        onSubmit={(event) => {
          event.preventDefault();
          setApplied(draft);
          setOffset(0);
        }}
      >
        <label className={LABEL_CLASS}>
          {t("status")}
          <select
            className={INPUT_CLASS}
            value={draft.status}
            onChange={(event) => setField("status", event.target.value)}
          >
            <option value="">{t("any")}</option>
            {EMAIL_DELIVERY_STATUSES.map((status) => (
              <option key={status} value={status}>
                {status}
              </option>
            ))}
          </select>
        </label>
        <label className={LABEL_CLASS}>
          {t("eventType")}
          <select
            className={INPUT_CLASS}
            value={draft.event_type}
            onChange={(event) => setField("event_type", event.target.value)}
          >
            <option value="">{t("any")}</option>
            {EVENT_TYPES.map((eventType) => (
              <option key={eventType} value={eventType}>
                {eventType}
              </option>
            ))}
          </select>
        </label>
        <label className={LABEL_CLASS}>
          {t("recipient")}
          <input
            type="email"
            className={INPUT_CLASS}
            value={draft.recipient}
            onChange={(event) => setField("recipient", event.target.value)}
          />
        </label>
        <label className={LABEL_CLASS}>
          {t("from")}
          <input
            type="datetime-local"
            className={INPUT_CLASS}
            value={draft.from}
            onChange={(event) => setField("from", event.target.value)}
          />
        </label>
        <label className={LABEL_CLASS}>
          {t("to")}
          <input
            type="datetime-local"
            className={INPUT_CLASS}
            value={draft.to}
            onChange={(event) => setField("to", event.target.value)}
          />
        </label>
        <div className="flex gap-2">
          <button type="submit" className={SECONDARY_BUTTON_CLASS}>
            {t("apply")}
          </button>
          <button
            type="button"
            className={SECONDARY_BUTTON_CLASS}
            onClick={() => {
              setDraft(EMPTY_DRAFT);
              setApplied(EMPTY_DRAFT);
              setOffset(0);
            }}
          >
            {t("reset")}
          </button>
        </div>
      </form>
      {query.isLoading ? (
        <LoadingState compact title={t("loading")} />
      ) : query.isError ? (
        <AdminQueryError
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          compact
          title={hasFilters ? t("noMatchesTitle") : t("emptyTitle")}
        />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-[#68647b]">
                <tr>
                  <th className="py-2 pr-4">{t("createdAt")}</th>
                  <th className="py-2 pr-4">{t("recipient")}</th>
                  <th className="py-2 pr-4">{t("eventType")}</th>
                  <th className="py-2 pr-4">{t("subject")}</th>
                  <th className="py-2 pr-4">{t("status")}</th>
                  <th className="py-2 pr-4">{t("attempts")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((log) => (
                  <tr key={log.id} className="border-t border-[#ece9f8]">
                    <td className="py-2 pr-4 whitespace-nowrap">
                      {log.created_at
                        ? new Date(log.created_at).toLocaleString()
                        : "—"}
                    </td>
                    <td className="py-2 pr-4 break-all">
                      {log.recipient_email}
                    </td>
                    <td className="py-2 pr-4">{log.event_type}</td>
                    <td className="py-2 pr-4">{log.subject}</td>
                    <td className="py-2 pr-4">{log.status}</td>
                    <td className="py-2 pr-4">{log.attempt_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-3 flex items-center justify-between gap-3 text-sm text-[#68647b]">
            <span>
              {t("range", {
                start: offset + 1,
                end: offset + items.length,
                total,
              })}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                className={SECONDARY_BUTTON_CLASS}
                disabled={offset === 0}
                onClick={() =>
                  setOffset(Math.max(0, offset - DELIVERY_LOG_PAGE_SIZE))
                }
              >
                {t("previous")}
              </button>
              <button
                type="button"
                className={SECONDARY_BUTTON_CLASS}
                disabled={offset + items.length >= total}
                onClick={() => setOffset(offset + DELIVERY_LOG_PAGE_SIZE)}
              >
                {t("next")}
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
