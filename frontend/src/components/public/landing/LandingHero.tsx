import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import { LandingAnswerPreview } from "@/components/public/landing/LandingAnswerPreview";
import {
  PRIMARY_BUTTON_CLASS,
  SECONDARY_BUTTON_CLASS,
  SiteIcon,
} from "@/components/public/site/primitives";
import type { PublicSiteLinks } from "@/lib/public-site/links";

export function LandingHero({ links }: { links: PublicSiteLinks }) {
  const t = useTranslations("public.landing.hero");
  const trustItems = [t("trustSoc2"), t("trustGdpr"), t("trustPrivateCloud")];

  return (
    <section
      aria-labelledby="landing-hero-title"
      className="from-site-canvas to-site-surface relative overflow-hidden bg-gradient-to-b px-4 pt-16 pb-20 lg:px-8 lg:pt-24 lg:pb-28"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 -z-0 h-[480px] bg-[radial-gradient(60%_60%_at_50%_0%,var(--site-accent-soft),transparent)]"
      />
      <div className="relative mx-auto flex w-full max-w-6xl flex-col items-center text-center">
        <h1
          id="landing-hero-title"
          className="rudix-site-rise text-site-ink max-w-4xl text-4xl font-semibold tracking-[-0.03em] text-balance break-words hyphens-auto sm:text-5xl lg:text-6xl lg:hyphens-manual"
        >
          <span className="block">{t("title")}</span>
          <span className="text-site-accent block">{t("titleHighlight")}</span>
        </h1>

        <p className="rudix-site-rise text-site-ink-muted mt-6 max-w-2xl text-base leading-7 text-pretty md:text-lg md:leading-8">
          {t("description")}
        </p>

        <div className="mt-9 flex w-full flex-col items-center justify-center gap-3.5 sm:w-auto sm:flex-row">
          <div
            className="rudix-cta-pop w-full sm:w-auto"
            style={{ animationDelay: "100ms" }}
          >
            <PublicActionLink
              href={links.requestDemo}
              className={`${PRIMARY_BUTTON_CLASS} rudix-cta-pulse group relative w-full sm:w-auto`}
            >
              <span
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 overflow-hidden rounded-full"
              >
                <span className="rudix-cta-sheen absolute inset-y-0 left-0 w-1/3 bg-gradient-to-r from-transparent via-white/40 to-transparent" />
              </span>
              <span className="relative">{t("primaryCta")}</span>
              <SiteIcon
                name="arrow_forward"
                className="rtl-mirror relative text-base transition-transform duration-200 group-hover:translate-x-1 motion-reduce:transition-none motion-reduce:group-hover:translate-x-0 rtl:group-hover:-translate-x-1"
              />
            </PublicActionLink>
          </div>
          <div
            className="rudix-cta-pop w-full sm:w-auto"
            style={{ animationDelay: "200ms" }}
          >
            <PublicActionLink
              href={links.docs}
              className={`${SECONDARY_BUTTON_CLASS} group w-full sm:w-auto`}
            >
              <SiteIcon
                name="upload"
                className="rudix-upload-float text-base"
              />
              {t("secondaryCta")}
            </PublicActionLink>
          </div>
        </div>

        <ul className="text-site-ink-muted mt-7 flex flex-wrap items-center justify-center gap-x-6 gap-y-2 text-xs font-medium">
          {trustItems.map((label, index) => (
            <li
              key={label}
              className="rudix-site-rise group inline-flex items-center gap-1.5"
              style={{ animationDelay: `${260 + index * 100}ms` }}
            >
              <span
                className="rudix-trust-check inline-flex transition-transform duration-200 group-hover:scale-110 motion-reduce:transition-none motion-reduce:group-hover:scale-100"
                style={{ animationDelay: `${340 + index * 100}ms` }}
              >
                <SiteIcon
                  name="verified"
                  className="text-site-success text-base"
                />
              </span>
              {label}
            </li>
          ))}
        </ul>

        <div className="rudix-site-rise mt-14 w-full lg:mt-16">
          <LandingAnswerPreview />
        </div>
      </div>
    </section>
  );
}
