import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  SectionHeading,
  SiteIcon,
  SiteSection,
} from "@/components/public/site/primitives";

const ADMIN_LINKS = [
  { key: "usageAnalyticsCta", href: "/admin/usage", icon: "insights" },
  { key: "auditLogsCta", href: "/admin/audit-logs", icon: "history" },
  { key: "monitoringCta", href: "/admin/monitoring", icon: "monitor_heart" },
] as const;

const FEATURES: readonly {
  key: "soc2" | "usageAnalytics";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "soc2", icon: "policy", pattern: "diagonal" },
  { key: "usageAnalytics", icon: "query_stats", pattern: "rings" },
];

const INTEGRATIONS: readonly {
  key: "apiFirst" | "futureReady" | "operatorVisibility";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "apiFirst", icon: "api", pattern: "dots" },
  { key: "futureReady", icon: "sync_alt", pattern: "grid" },
  { key: "operatorVisibility", icon: "tune", pattern: "concentric" },
];

export function ProductAdmin() {
  const t = useTranslations("public.product.admin");

  return (
    <SiteSection
      labelledBy="product-admin-title"
      className="bg-site-surface border-site-border border-y"
    >
      <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
        <SectionHeading
          id="product-admin-title"
          eyebrow={t("eyebrow")}
          title={t("heading")}
          description={t("description")}
        />
        <div className="flex flex-wrap gap-2">
          {ADMIN_LINKS.map((item) => (
            <PublicActionLink
              key={item.key}
              href={item.href}
              className="border-site-border bg-site-canvas text-site-ink hover:border-site-accent inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors"
            >
              <SiteIcon
                name={item.icon}
                className="text-site-accent-ink text-sm"
              />
              {t(item.key)}
            </PublicActionLink>
          ))}
        </div>
      </div>
      <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-2">
        {FEATURES.map((item) => (
          <PatternCard
            key={item.key}
            icon={item.icon}
            pattern={item.pattern}
            title={t(`${item.key}Title`)}
            description={t(`${item.key}Desc`)}
          />
        ))}
      </ul>
    </SiteSection>
  );
}

export function ProductIntegration() {
  const t = useTranslations("public.product.integration");

  return (
    <SiteSection labelledBy="product-integration-title">
      <SectionHeading
        id="product-integration-title"
        eyebrow={t("eyebrow")}
        title={t("heading")}
      />
      <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-3">
        {INTEGRATIONS.map((item) => (
          <PatternCard
            key={item.key}
            icon={item.icon}
            pattern={item.pattern}
            title={t(`${item.key}Title`)}
            description={t(`${item.key}Desc`)}
          />
        ))}
      </ul>
    </SiteSection>
  );
}
