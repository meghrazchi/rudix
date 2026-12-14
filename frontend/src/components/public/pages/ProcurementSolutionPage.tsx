"use client";

import Image from "next/image";
import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  PrimaryLink,
  SiteCtaPanel,
  SiteSplitHero,
} from "@/components/public/site/SiteBlocks";
import { MockAnswer, MockQuestion } from "@/components/public/site/SiteMocks";
import {
  SectionHeading,
  SiteIcon,
  SiteSection,
} from "@/components/public/site/primitives";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const PROBLEMS: readonly {
  key: "questionnaires" | "contracts" | "risk";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "questionnaires", icon: "assignment_late", pattern: "dots" },
  { key: "contracts", icon: "compare_arrows", pattern: "grid" },
  { key: "risk", icon: "warning_amber", pattern: "concentric" },
];

const SOURCES = [
  { key: "soc2", icon: "description" },
  { key: "rfp", icon: "fact_check" },
  { key: "contracts", icon: "gavel" },
  { key: "questionnaires", icon: "security" },
] as const;

const STEPS: readonly {
  key: "01" | "02" | "03" | "04";
  pattern: PatternVariant;
}[] = [
  { key: "01", pattern: "diagonal" },
  { key: "02", pattern: "rings" },
  { key: "03", pattern: "diamonds" },
  { key: "04", pattern: "crosshair" },
];

/** Procurement solution page — Vendor Evaluation & Comparison layout. */
export function ProcurementSolutionPage() {
  const tp = useTranslations("public");
  const t = useTranslations("public.procurement");
  const links = resolvePublicSiteLinks();

  return (
    <div className="bg-site-surface text-site-ink">
      <SiteSplitHero
        id="proc-hero-title"
        className="from-site-canvas to-site-surface bg-gradient-to-b"
        breadcrumb={[
          { label: tp("home"), href: "/" },
          { label: tp("breadcrumb.solutions"), href: "/solutions" },
          { label: t("breadcrumb") },
        ]}
        badge={t("hero.badge")}
        title={t("hero.heading")}
        description={t("hero.description")}
        actions={
          <PrimaryLink
            href={links.requestDemo}
            label={t("hero.secondaryCta")}
          />
        }
        aside={
          <figure className="border-site-border bg-site-surface w-full rounded-2xl border p-2 shadow-[0_24px_60px_-32px_rgba(15,17,23,0.25)]">
            <div className="relative aspect-[4/3] w-full overflow-hidden rounded-xl">
              <Image
                src="/images/solutions/procurement/vendor-dashboard.jpg"
                alt={t("heroImageAlt")}
                fill
                className="object-cover"
                sizes="(max-width: 1024px) 100vw, 50vw"
                priority
              />
            </div>
          </figure>
        }
      />

      {/* Section 1: Side-by-side Vendor Comparison Q&A */}
      <SiteSection
        labelledBy="proc-queries-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="proc-queries-title"
          title={t("exampleQueries.heading")}
        />
        <ul className="mt-10 grid grid-cols-1 gap-5 lg:grid-cols-2">
          {[1, 2].map((n) => (
            <li
              key={n}
              className="border-site-border bg-site-surface hover:border-site-accent min-w-0 space-y-4 rounded-2xl border p-5 transition-colors md:p-6"
            >
              <MockQuestion>{t(`exampleQueries.q${n}`)}</MockQuestion>
              <MockAnswer label={t("exampleQueries.analysisLabel")}>
                {t(`exampleQueries.a${n}`)}
              </MockAnswer>
            </li>
          ))}
        </ul>
        <p className="text-site-ink-muted mt-6 flex max-w-3xl items-start gap-2 text-sm leading-6">
          <SiteIcon name="info" className="text-site-accent mt-0.5 text-base" />
          <span className="min-w-0">{t("cta.disclaimer")}</span>
        </p>
      </SiteSection>

      {/* Section 2: 2x2 Evaluation Engine Grid */}
      <SiteSection
        labelledBy="proc-engine-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="proc-engine-title"
          title={t("engine.heading")}
          description={t("engine.description")}
        />
        <ol className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-2">
          {STEPS.map((step) => (
            <PatternCard
              key={step.key}
              badge={t(`engine.step${step.key}Label`)}
              pattern={step.pattern}
              title={t(`engine.step${step.key}Title`)}
              description={t(`engine.step${step.key}Body`)}
            />
          ))}
        </ol>
      </SiteSection>

      {/* Section 3: Centered Vendor Artifact Strip + Capability Checks */}
      <SiteSection
        labelledBy="proc-doc-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="proc-doc-title"
          align="center"
          title={t("documentSources.heading")}
          description={t("documentSources.description")}
        />
        <ul className="mt-12 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {SOURCES.map((s) => (
            <li
              key={s.key}
              className="border-site-border bg-site-surface hover:border-site-accent flex min-w-0 items-center gap-3 rounded-2xl border p-5 transition-colors"
            >
              <span className="bg-site-accent-soft text-site-accent-ink flex h-10 w-10 shrink-0 items-center justify-center rounded-xl">
                <SiteIcon name={s.icon} className="text-xl" />
              </span>
              <span className="text-site-ink min-w-0 text-sm font-semibold break-words">
                {t(`documentSources.${s.key}`)}
              </span>
            </li>
          ))}
        </ul>
        <ul className="border-site-border bg-site-surface mt-8 grid grid-cols-1 gap-4 rounded-2xl border p-6 md:grid-cols-3">
          {[0, 1, 2].map((n) => (
            <li key={n} className="flex items-start gap-2.5">
              <SiteIcon
                name="check"
                className="text-site-accent mt-0.5 shrink-0 text-base"
              />
              <span className="text-site-ink-muted min-w-0 text-sm leading-6">
                {t(`documentSources.feature${n}`)}
              </span>
            </li>
          ))}
        </ul>
      </SiteSection>

      {/* Section 4: Procurement Bottlenecks */}
      <SiteSection labelledBy="proc-problem-title" className="bg-site-surface">
        <SectionHeading
          id="proc-problem-title"
          title={t("problems.heading")}
          description={t("problems.description")}
        />
        <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-3">
          {PROBLEMS.map((p) => (
            <PatternCard
              key={p.key}
              icon={p.icon}
              pattern={p.pattern}
              title={t(`problems.${p.key}Title`)}
              description={t(`problems.${p.key}Body`)}
            />
          ))}
        </ul>
      </SiteSection>

      <SiteCtaPanel
        id="proc-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.primaryCta") }}
      />
    </div>
  );
}
