import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  PRIMARY_BUTTON_CLASS,
  SECONDARY_BUTTON_CLASS,
  SectionHeading,
  SiteIcon,
  SiteSection,
  TEXT_LINK_ARROW_CLASS,
  TEXT_LINK_CLASS,
} from "@/components/public/site/primitives";
import type { PublicSiteLinks } from "@/lib/public-site/links";

function ComplianceCard({ title, items }: { title: string; items: string[] }) {
  return (
    <div className="border-site-border bg-site-surface rounded-xl border p-8">
      <h3 className="text-site-ink mb-4 text-base font-semibold">{title}</h3>
      <ul className="text-site-ink-muted space-y-3 text-sm leading-6">
        {items.map((item) => (
          <li key={item} className="flex items-start gap-2.5">
            <span
              aria-hidden="true"
              className="bg-site-accent mt-2 h-1.5 w-1.5 shrink-0 rounded-full"
            />
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function SecurityCompliance({ links }: { links: PublicSiteLinks }) {
  const t = useTranslations("public.security");

  return (
    <SiteSection
      labelledBy="security-readiness-title"
      className="bg-site-surface border-site-border border-y"
    >
      <SectionHeading
        id="security-readiness-title"
        eyebrow={t("compliance.eyebrow")}
        title={t("compliance.heading")}
        description={t("compliance.description")}
      />

      <div className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-2">
        <ComplianceCard
          title={t("compliance.heading")}
          items={[0, 1, 2].map((i) => t(`compliance.readiness${i}`))}
        />
        <ComplianceCard
          title={t("compliance.retentionHeading")}
          items={[0, 1, 2].map((i) => t(`compliance.retention${i}`))}
        />
      </div>

      <PublicActionLink
        href={links.securityContact}
        className={`${TEXT_LINK_CLASS} mt-8`}
      >
        <span>{t("cta.primaryCta")}</span>
        <SiteIcon name="arrow_forward" className={TEXT_LINK_ARROW_CLASS} />
      </PublicActionLink>
    </SiteSection>
  );
}

export function SecurityCta({ links }: { links: PublicSiteLinks }) {
  const t = useTranslations("public.security.cta");

  return (
    <section
      id="security-review"
      aria-labelledby="security-cta-title"
      className="bg-site-surface border-site-border border-t px-4 py-20 lg:px-8 lg:py-28"
    >
      <div className="mx-auto max-w-3xl text-center">
        <h2
          id="security-cta-title"
          className="text-site-ink text-3xl font-semibold tracking-tight text-balance break-words hyphens-auto md:text-4xl lg:hyphens-manual"
        >
          {t("heading")}
        </h2>
        <p className="text-site-ink-muted mx-auto mt-4 max-w-xl text-base leading-7 md:text-lg">
          {t("description")}
        </p>
        <div className="mt-9 flex flex-col items-center justify-center gap-3 sm:flex-row">
          <PublicActionLink
            href={links.securityContact}
            className={`${PRIMARY_BUTTON_CLASS} w-full sm:w-auto`}
          >
            {t("primaryCta")}
            <SiteIcon name="arrow_forward" className="rtl-mirror text-base" />
          </PublicActionLink>
          <PublicActionLink
            href={links.requestDemo}
            className={`${SECONDARY_BUTTON_CLASS} w-full sm:w-auto`}
          >
            {t("secondaryCta")}
          </PublicActionLink>
        </div>
      </div>
    </section>
  );
}
