"use client";

import { ReceiptText } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { getBillingCapabilities, getInvoices } from "@/lib/api/billing";
import { InvoicesTable } from "@/components/settings/billing/InvoicesTable";
import { queryKeys } from "@/lib/api/query";

export function InvoiceSection({
  capabilities,
}: {
  capabilities: ReturnType<typeof getBillingCapabilities>;
}) {
  const t = useTranslations("settings.billing");

  const invoicesQuery = useQuery({
    queryKey: queryKeys.billing.invoices,
    queryFn: getInvoices,
    enabled: capabilities.invoicesEnabled,
    retry: false,
  });
  const invoices = invoicesQuery.data ?? [];

  return (
    <section
      className="overflow-hidden rounded-2xl border border-[#c7c4d8] bg-white shadow-sm"
      aria-label="Invoice history section"
    >
      <div className="flex items-center justify-between border-b border-[#e4e1ee] px-6 py-4">
        <div className="flex items-center gap-3">
          <ReceiptText
            size={20}
            className="text-[#3525cd]"
            aria-hidden="true"
          />
          <h2 className="text-lg font-semibold text-[#1b1b24]">
            {t("invoices.title")}
          </h2>
        </div>
      </div>

      {!capabilities.invoicesEnabled ? (
        <div className="p-6">
          <p className="text-sm text-[#777587]">{t("invoices.unavailable")}</p>
        </div>
      ) : invoicesQuery.isLoading ? (
        <div className="p-6">
          <LoadingState compact title={t("invoices.loading")} />
        </div>
      ) : invoicesQuery.isError ? (
        <div className="p-6">
          {isApiClientError(invoicesQuery.error) &&
          invoicesQuery.error.status === 429 ? (
            <RateLimitState
              compact
              onRetry={() => {
                void invoicesQuery.refetch();
              }}
            />
          ) : (
            <ErrorState
              compact
              error={invoicesQuery.error}
              description={getApiErrorMessage(invoicesQuery.error)}
              onRetry={() => {
                void invoicesQuery.refetch();
              }}
            />
          )}
        </div>
      ) : invoices.length === 0 ? (
        <div className="p-6">
          <p className="text-sm text-[#777587]">{t("invoices.noInvoices")}</p>
        </div>
      ) : (
        <InvoicesTable invoices={invoices} />
      )}
    </section>
  );
}

// ── Portal Fallback ───────────────────────────────────────────────────────────
