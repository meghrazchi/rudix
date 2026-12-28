"use client";

import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import {
  FigureTable,
  type FigureColumn,
} from "@/components/admin/insights/FigureTable";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { SectionState } from "@/components/ui/SectionState";
import type { SupportedLocale } from "@/i18n/routing";
import {
  getInvoices,
  isSafeRedirectUrl,
  type Invoice,
} from "@/lib/api/billing";
import { queryKeys } from "@/lib/api/query";
import { formatDate } from "@/lib/i18n-format";

/**
 * Invoices of the payment provider. Without one the server works a monthly
 * amount out from usage and calls it an invoice; it is shown as an estimate.
 */
export function InvoiceSection({ estimated }: { estimated: boolean }) {
  const t = useTranslations("settings.billing.invoices");
  const locale = useLocale() as SupportedLocale;
  const { money } = useFigures();
  const query = useQuery({
    queryKey: queryKeys.billing.invoices,
    queryFn: getInvoices,
    retry: false,
  });
  const invoices = query.data ?? [];
  const month = (value: string) =>
    new Intl.DateTimeFormat(locale, {
      month: "long",
      year: "numeric",
      timeZone: "UTC",
    }).format(new Date(value));
  const amount: FigureColumn<Invoice> = {
    id: "amount",
    header: t("amount"),
    align: "end",
    cell: (invoice) => money(invoice.amount_usd),
  };
  const columns: FigureColumn<Invoice>[] = estimated
    ? [
        {
          id: "month",
          header: t("month"),
          cell: (invoice) => month(invoice.date),
        },
        amount,
      ]
    : [
        { id: "id", header: t("invoiceId"), cell: (invoice) => invoice.id },
        {
          id: "date",
          header: t("date"),
          cell: (invoice) => formatDate(invoice.date, locale),
        },
        {
          id: "status",
          header: t("status"),
          cell: (invoice) => t(`states.${invoice.status}`),
        },
        amount,
        {
          id: "file",
          header: t("file"),
          align: "end",
          cell: (invoice) =>
            invoice.download_url && isSafeRedirectUrl(invoice.download_url) ? (
              <a
                href={invoice.download_url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={t("downloadAriaLabel", { id: invoice.id })}
                className="app-focus text-app-accent rounded hover:underline"
              >
                {t("download")}
              </a>
            ) : (
              "-"
            ),
        },
      ];
  const title = estimated ? t("estimateTitle") : t("title");
  return (
    <Section
      title={title}
      description={estimated ? t("estimateHint") : undefined}
    >
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={invoices.length === 0}
        emptyTitle={t("noInvoices")}
      >
        <FigureTable
          label={title}
          columns={columns}
          rows={invoices}
          rowId={(invoice) => invoice.id}
        />
      </SectionState>
    </Section>
  );
}
