"use client";

import { Download } from "lucide-react";
import { useTranslations } from "next-intl";
import { type Invoice, isSafeRedirectUrl } from "@/lib/api/billing";
import {
  formatCurrency,
  formatDate,
  InvoiceStatusBadge,
} from "@/components/settings/billing/billingShared";

/** Invoice rows; hosted invoice links open in a new tab without an opener. */
export function InvoicesTable({ invoices }: { invoices: Invoice[] }) {
  const t = useTranslations("settings.billing");

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="bg-[#f5f2ff] text-[10px] font-semibold tracking-widest text-[#464555] uppercase">
          <tr>
            <th className="px-6 py-3">{t("invoices.invoiceId")}</th>
            <th className="px-6 py-3">{t("invoices.date")}</th>
            <th className="px-6 py-3">{t("invoices.amount")}</th>
            <th className="px-6 py-3">{t("invoices.status")}</th>
            <th className="px-6 py-3 text-right">{t("invoices.action")}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#e4e1ee]">
          {invoices.map((inv) => (
            <tr
              key={inv.id}
              className="transition-colors hover:bg-[#f5f2ff]/40"
            >
              <td className="px-6 py-3 font-mono text-xs text-[#464555]">
                {inv.id}
              </td>
              <td className="px-6 py-3 text-[#1b1b24]">
                {formatDate(inv.date)}
              </td>
              <td className="px-6 py-3 font-semibold text-[#1b1b24]">
                {formatCurrency(inv.amount_usd)}
              </td>
              <td className="px-6 py-3">
                <InvoiceStatusBadge status={inv.status} />
              </td>
              <td className="px-6 py-3 text-right">
                {inv.download_url && isSafeRedirectUrl(inv.download_url) ? (
                  <a
                    href={inv.download_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={t("invoices.downloadAriaLabel", { id: inv.id })}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-[#3525cd] hover:underline"
                  >
                    <Download size={14} aria-hidden="true" />
                    {t("invoices.download")}
                  </a>
                ) : (
                  <span className="text-xs text-[#aaa6b8]">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
