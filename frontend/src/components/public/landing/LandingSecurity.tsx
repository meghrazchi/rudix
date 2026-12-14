import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  SiteIcon,
  SiteSection,
  TEXT_LINK_ARROW_CLASS,
  TEXT_LINK_CLASS,
} from "@/components/public/site/primitives";
import type { PublicSiteLinks } from "@/lib/public-site/links";

const FEATURES: readonly {
  key: "dataIsolation" | "auditLogs" | "encryption";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "dataIsolation", icon: "domain", pattern: "hatch" },
  { key: "auditLogs", icon: "history_edu", pattern: "grid" },
  { key: "encryption", icon: "lock", pattern: "concentric" },
];

export function LandingSecurity({ links }: { links: PublicSiteLinks }) {
  const t = useTranslations("public.landing.security");
  const nav = useTranslations("public.nav.items");

  return (
    <SiteSection
      id="security"
      labelledBy="landing-security-title"
      className="bg-site-surface border-site-border border-y"
    >
      <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
        <div className="max-w-2xl">
          <p className="border-site-border bg-site-surface text-site-accent-ink inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium">
            <SiteIcon name="shield_lock" className="text-sm" />
            {t("eyebrow")}
          </p>
          <h2
            id="landing-security-title"
            className="text-site-ink mt-4 text-3xl font-semibold tracking-tight text-balance break-words hyphens-auto md:text-4xl lg:hyphens-manual"
          >
            {t("heading")}
          </h2>
          <p className="text-site-ink-muted mt-4 text-base leading-7 md:text-lg">
            {t("description")}
          </p>
        </div>
        <PublicActionLink
          href={links.security}
          className={`${TEXT_LINK_CLASS} shrink-0`}
        >
          <span>{nav("security")}</span>
          <SiteIcon name="arrow_forward" className={TEXT_LINK_ARROW_CLASS} />
        </PublicActionLink>
      </div>
      <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-3">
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
