"use client";

import Image from "next/image";
import { useTranslations } from "next-intl";

import { SiteIcon, SiteSection } from "@/components/public/site/primitives";

const SHARED_VALUES = [
  { key: "secureUpload", icon: "cloud_upload" },
  { key: "citationBacked", icon: "format_quote" },
  { key: "evaluationQuality", icon: "fact_check" },
  { key: "governance", icon: "shield_person" },
] as const;

/**
 * 2-column split Shared Value section pairing the four core platform pillars
 * with a workspace visual, following the Stitch public site redesign.
 */
export function SolutionsSharedValueSection() {
  const t = useTranslations("public.solutions.crossValue");

  return (
    <SiteSection
      labelledBy="solutions-value-title"
      className="bg-site-surface border-site-border border-y"
    >
      <div className="grid grid-cols-1 items-center gap-12 lg:grid-cols-12 lg:gap-16">
        <div className="lg:col-span-6">
          <div className="mb-8">
            <h2
              id="solutions-value-title"
              className="text-site-ink text-3xl font-semibold tracking-tight text-balance break-words hyphens-auto md:text-4xl lg:hyphens-manual"
            >
              {t("heading")}
            </h2>
            <p className="text-site-ink-muted mt-3 text-base leading-7 md:text-lg">
              {t("description")}
            </p>
          </div>

          <ul className="divide-site-border/80 border-site-border/80 divide-y border-y">
            {SHARED_VALUES.map((item) => (
              <li key={item.key} className="flex items-start gap-4 py-4">
                <span className="bg-site-accent-soft text-site-accent-ink mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg">
                  <SiteIcon name={item.icon} className="text-lg" />
                </span>
                <div className="min-w-0">
                  <h3 className="text-site-ink text-sm font-semibold">
                    {t(`${item.key}Title`)}
                  </h3>
                  <p className="text-site-ink-muted mt-0.5 text-sm leading-6">
                    {t(`${item.key}Desc`)}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        </div>

        <div className="lg:col-span-6">
          <div className="border-site-border bg-site-muted relative aspect-[4/5] w-full overflow-hidden rounded-xl border lg:aspect-[5/6]">
            <Image
              src="/images/solutions/shared-value-dashboard.webp"
              alt={t("imageAlt")}
              fill
              className="object-cover object-top"
              sizes="(max-width: 1024px) 100vw, 50vw"
            />
          </div>
        </div>
      </div>
    </SiteSection>
  );
}
