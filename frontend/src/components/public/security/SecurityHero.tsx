import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  PRIMARY_BUTTON_CLASS,
  SECONDARY_BUTTON_CLASS,
  SiteIcon,
} from "@/components/public/site/primitives";
import type { PublicSiteLinks } from "@/lib/public-site/links";

const TRUST_HIGHLIGHTS = [
  { callout: "orgIsolationCallout", title: "orgIsolationTitle" },
  { callout: "accessControlCallout", title: "accessControlTitle" },
  { callout: "auditLogsCallout", title: "auditLogsTitle" },
] as const;

export function SecurityHero({ links }: { links: PublicSiteLinks }) {
  const t = useTranslations("public.security");

  return (
    <section
      aria-labelledby="security-hero-title"
      className="from-site-canvas to-site-surface relative overflow-hidden bg-gradient-to-b px-4 pt-16 pb-20 lg:px-8 lg:pt-24 lg:pb-24"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-[440px] bg-[radial-gradient(55%_60%_at_50%_0%,var(--site-accent-soft),transparent)]"
      />
      <div className="relative mx-auto w-full max-w-6xl">
        <div className="rudix-site-rise mx-auto max-w-3xl text-center">
          <h1
            id="security-hero-title"
            className="text-site-ink text-4xl font-semibold tracking-[-0.03em] text-balance break-words hyphens-auto sm:text-5xl lg:hyphens-manual"
          >
            {t("hero.heading")}
          </h1>
          <p className="text-site-ink-muted mx-auto mt-6 max-w-2xl text-base leading-7 md:text-lg md:leading-8">
            {t("hero.description")}
          </p>
          <div className="mt-10 flex flex-col items-center justify-center gap-3 sm:flex-row">
            <PublicActionLink
              href={links.securityContact}
              className={`${PRIMARY_BUTTON_CLASS} w-full sm:w-auto`}
            >
              {t("hero.primaryCta")}
              <SiteIcon name="arrow_forward" className="rtl-mirror text-base" />
            </PublicActionLink>
            <a
              href="#security-pillars"
              className={`${SECONDARY_BUTTON_CLASS} w-full sm:w-auto`}
            >
              {t("hero.secondaryCta")}
            </a>
          </div>
        </div>

        <ul className="mx-auto mt-16 grid max-w-5xl grid-cols-1 gap-6 pt-4 md:grid-cols-3 md:gap-8">
          {TRUST_HIGHLIGHTS.map((item, index) => (
            <li
              key={item.callout}
              className="rudix-site-rise group flex items-start justify-start gap-3 rounded-xl px-2 py-2 transition-transform duration-200 hover:-translate-y-0.5 motion-reduce:transition-none motion-reduce:hover:translate-y-0 md:justify-center"
              style={{ animationDelay: `${140 + index * 120}ms` }}
            >
              <span
                className="rudix-trust-check text-site-accent mt-0.5 flex shrink-0 items-center justify-center transition-transform duration-200 group-hover:scale-110 motion-reduce:transition-none motion-reduce:group-hover:scale-100"
                style={{ animationDelay: `${220 + index * 120}ms` }}
              >
                <SiteIcon name="check" className="text-base" />
              </span>
              <div className="flex flex-col gap-0.5">
                <span className="text-site-ink text-sm font-semibold whitespace-nowrap">
                  {t(`pillars.${item.callout}`)}
                </span>
                <span className="text-site-ink-subtle text-xs whitespace-nowrap">
                  {t(`pillars.${item.title}`)}
                </span>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
