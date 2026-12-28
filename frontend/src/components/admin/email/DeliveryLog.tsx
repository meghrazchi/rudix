"use client";

import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CalendarRange } from "lucide-react";
import { useTranslations } from "next-intl";

import { useEmailLabels } from "@/components/admin/email/email-labels";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { useFigures } from "@/components/admin/insights/use-figures";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import {
  useUrlFilter,
  useUrlPage,
  useUrlState,
} from "@/components/ui/use-url-state";
import {
  EMAIL_DELIVERY_STATUSES,
  getEmailStatus,
  listEmailDeliveryLogs,
  type EmailDeliveryLogFilters,
  type EmailDeliveryLogItem,
  type EmailDeliveryStatus,
  type EmailEventType,
} from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

const PAGE_SIZE = 25;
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
  "automation_result",
];
const PROBLEMS: readonly string[] = ["failed", "bounced"];

/** Every message that was sent, newest first. */
export function DeliveryLog() {
  const t = useTranslations("adminEmail.logs");
  const { eventLabel } = useEmailLabels();
  const figures = useFigures();
  const [status, setStatus] = useUrlFilter<EmailDeliveryStatus>(
    "status",
    EMAIL_DELIVERY_STATUSES,
  );
  const [event, setEvent] = useUrlFilter<EmailEventType>("event", EVENT_TYPES);
  // An email address stays out of the address of the page.
  const [recipient, setRecipient] = useState("");
  const [from, setFrom] = useUrlState("from", "");
  const [to, setTo] = useUrlState("to", "");
  const [page, setPage] = useUrlPage();
  const typed = useDebouncedValue(recipient.trim());
  const filters: EmailDeliveryLogFilters = {
    status: status ?? "",
    event_type: event ?? "",
    recipient: typed,
    // Whole days, in the time zone of the reader.
    from: from ? `${from}T00:00:00` : "",
    to: to ? `${to}T23:59:59` : "",
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const log = useQuery({
    queryKey: queryKeys.adminEmail.deliveryLogs(filters),
    queryFn: () => listEmailDeliveryLogs(filters),
    placeholderData: keepPreviousData,
  });
  const first =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value);
      setPage(1);
    };
  const columns: TableColumn<EmailDeliveryLogItem>[] = [
    {
      id: "recipient",
      header: t("recipient"),
      cell: (row) => <span dir="ltr">{row.recipient_email}</span>,
    },
    {
      id: "event",
      header: t("eventType"),
      cell: (row) => eventLabel(row.event_type),
    },
    { id: "subject", header: t("subject"), cell: (row) => row.subject },
    {
      id: "status",
      header: t("status"),
      cell: (row) => (
        <span
          className={
            PROBLEMS.includes(row.status) ? "text-app-danger" : undefined
          }
        >
          {t(`statuses.${row.status}`)}
        </span>
      ),
    },
    {
      id: "attempts",
      header: t("attempts"),
      align: "end",
      defaultHidden: true,
      cell: (row) => row.attempt_count,
    },
    {
      id: "created",
      header: t("createdAt"),
      cell: (row) => <RelativeDate value={row.created_at} />,
    },
  ];

  return (
    <div className="space-y-4">
      <LastDay />
      <DataTable
        label={t("title")}
        columns={columns}
        rows={log.data?.items ?? []}
        rowId={(row) => row.id}
        storageKey="email-log"
        search={{
          value: recipient,
          onChange: first(setRecipient),
          placeholder: t("searchRecipient"),
        }}
        filters={[
          {
            id: "status",
            label: t("status"),
            value: status,
            onChange: (value) => first(setStatus)(value as typeof status),
            options: EMAIL_DELIVERY_STATUSES.map((value) => ({
              value,
              label: t(`statuses.${value}`),
            })),
          },
          {
            id: "event",
            label: t("eventType"),
            value: event,
            onChange: (value) => first(setEvent)(value as typeof event),
            options: EVENT_TYPES.map((value) => ({
              value,
              label: eventLabel(value),
            })),
          },
        ]}
        toolbarActions={
          <>
            {from || to ? (
              <span className="text-app-ink-muted text-sm">
                {t("between", {
                  from: from ? figures.day(from) : "...",
                  to: to ? figures.day(to) : "...",
                })}
              </span>
            ) : null}
            <Popover
              label={t("time")}
              icon={<CalendarRange aria-hidden="true" className="h-4 w-4" />}
            >
              <div className="w-56 space-y-3 p-3">
                <Field label={t("from")}>
                  <Input
                    type="date"
                    value={from}
                    onChange={(event) => first(setFrom)(event.target.value)}
                  />
                </Field>
                <Field label={t("to")}>
                  <Input
                    type="date"
                    value={to}
                    onChange={(event) => first(setTo)(event.target.value)}
                  />
                </Field>
              </div>
            </Popover>
          </>
        }
        isLoading={log.isPending}
        error={log.error}
        onRetry={() => void log.refetch()}
        // The table knows its own filters, but not the dates.
        emptyTitle={from || to ? t("noMatchesTitle") : t("emptyTitle")}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: log.data?.total ?? 0,
          onPageChange: setPage,
        }}
      />
    </div>
  );
}

/** What was sent since yesterday, in one sentence. */
function LastDay() {
  const t = useTranslations("adminEmail.status");
  const figures = useFigures();
  const status = useQuery({
    queryKey: queryKeys.adminEmail.status,
    queryFn: getEmailStatus,
  });
  if (!status.data) return null;
  const { sent, failed, queued } = status.data.deliveries_24h;
  return (
    <p className="text-app-ink text-base">
      {t("last24h", {
        sent: figures.number(sent),
        failed: figures.number(failed),
        queued: figures.number(queued),
      })}
    </p>
  );
}
