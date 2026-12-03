"use client";

import { useTranslations } from "next-intl";

import { formatInteger, formatUsd } from "@/lib/dashboard";

type UsageItem = {
  key: string;
  event_count: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
};

const SOURCE_KEYS = ["organization", "platform", "mixed", "unknown"] as const;

/** Display label for a credential source; unknown values are shown as is. */
function useSourceLabel(): (key: string) => string {
  const t = useTranslations("adminCredentialBreakdown");
  return (key) =>
    (SOURCE_KEYS as readonly string[]).includes(key)
      ? t(`source.${key as (typeof SOURCE_KEYS)[number]}`)
      : key;
}

function UsageTable({ title, items }: { title: string; items: UsageItem[] }) {
  const t = useTranslations("adminCredentialBreakdown");
  const label = useSourceLabel();
  return (
    <div className="overflow-x-auto">
      <h3 className="mb-2 text-sm font-semibold text-[#2a2640]">{title}</h3>
      <table className="min-w-full text-left text-sm">
        <thead>
          <tr className="text-xs text-[#68647b]">
            <th className="px-3 py-2">{t("name")}</th>
            <th className="px-3 py-2">{t("events")}</th>
            <th className="px-3 py-2">{t("tokens")}</th>
            <th className="px-3 py-2">{t("cost")}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.key} className="border-t border-[#ece9f7]">
              <td className="px-3 py-2 text-[#2a2640]">{label(item.key)}</td>
              <td className="px-3 py-2">{formatInteger(item.event_count)}</td>
              <td className="px-3 py-2">
                {formatInteger(item.input_tokens + item.output_tokens)}
              </td>
              <td className="px-3 py-2">
                {formatUsd(item.estimated_cost_usd)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Usage per provider and per key source (organization or platform), R11-10. */
export function UsageCredentialBreakdown({
  providers,
  sources,
}: {
  providers: UsageItem[];
  sources: UsageItem[];
}) {
  const t = useTranslations("adminCredentialBreakdown");
  if (providers.length === 0 && sources.length === 0) return null;
  return (
    <section className="space-y-4 rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm">
      <div>
        <h2 className="text-lg font-bold text-[#2a2640]">{t("title")}</h2>
        <p className="mt-1 text-sm text-[#68647b]">{t("description")}</p>
      </div>
      {providers.length > 0 ? (
        <UsageTable title={t("byProvider")} items={providers} />
      ) : null}
      {sources.length > 0 ? (
        <UsageTable title={t("bySource")} items={sources} />
      ) : null}
    </section>
  );
}

/** Event counts per key source for the provider health page, R11-10. */
export function SourceCountChips({
  breakdown,
}: {
  breakdown: Record<string, number> | undefined;
}) {
  const t = useTranslations("adminCredentialBreakdown");
  const label = useSourceLabel();
  const entries = Object.entries(breakdown ?? {}).sort(([, a], [, b]) => b - a);
  if (entries.length === 0) return null;
  return (
    <div className="rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm">
      <h2 className="text-lg font-bold text-[#2a2640]">{t("bySource")}</h2>
      <div className="mt-3 flex flex-wrap gap-2">
        {entries.map(([key, count]) => (
          <span
            key={key}
            className="rounded-full border border-[#d2cee6] bg-[#f5f3ff] px-3 py-1 text-xs font-semibold text-[#3f3b58]"
          >
            {label(key)}: {formatInteger(count)}
          </span>
        ))}
      </div>
    </div>
  );
}
