"use client";

import Image from "next/image";
import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  PrimaryLink,
  QueryList,
  SecondaryLink,
  SiteCtaPanel,
  SiteSplitHero,
  SourceChips,
} from "@/components/public/site/SiteBlocks";
import {
  MockAnswer,
  MockFrame,
  MockQuestion,
} from "@/components/public/site/SiteMocks";
import {
  SectionHeading,
  SiteSection,
} from "@/components/public/site/primitives";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const PROBLEMS: readonly {
  key: "archive" | "steps" | "risk";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "archive", icon: "inventory_2", pattern: "dots" },
  { key: "steps", icon: "timer", pattern: "grid" },
  { key: "risk", icon: "warning", pattern: "concentric" },
];

const SOURCES = [
  { key: "runbooks", icon: "description" },
  { key: "sops", icon: "menu_book" },
  { key: "troubleshooting", icon: "build" },
  { key: "deployment", icon: "rocket_launch" },
  { key: "escalation", icon: "notification_important" },
  { key: "recovery", icon: "settings_backup_restore" },
] as const;

/** Operations solution page — Runbook Command & Incident Pipeline layout. */
export function OperationsSolutionPage() {
  const tp = useTranslations("public");
  const t = useTranslations("public.operations");
  const links = resolvePublicSiteLinks();

  return (
    <div className="bg-site-surface text-site-ink">
      <SiteSplitHero
        id="ops-hero-title"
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
          <>
            <PrimaryLink
              href={links.requestDemo}
              label={t("hero.primaryCta")}
            />
            <SecondaryLink href={links.docs} label={t("hero.secondaryCta")} />
          </>
        }
        aside={
          <MockFrame>
            <MockQuestion>{t("exampleQueries.mockQuestion")}</MockQuestion>
            <MockAnswer
              label="Rudix"
              sources={[t("exampleQueries.mockCitations")]}
            >
              <p className="font-medium break-words">
                {t("exampleQueries.mockIntro")}
              </p>
              <ul className="text-site-ink-muted mt-2 space-y-1.5 font-mono text-xs leading-5 break-words">
                <li>{t("exampleQueries.mockStep1")}</li>
                <li>{t("exampleQueries.mockStep2")}</li>
                <li>{t("exampleQueries.mockStep3")}</li>
              </ul>
            </MockAnswer>
          </MockFrame>
        }
      />

      {/* Section 1: Ops visual showcase + runbook source inventory */}
      <SiteSection
        labelledBy="ops-doc-sources-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-center gap-12 lg:grid-cols-12">
          <div className="border-site-border bg-site-muted relative aspect-[4/3] w-full overflow-hidden rounded-2xl border lg:col-span-6">
            <Image
              src="/images/solutions/operations/terminal-ops.jpg"
              alt={t("terminalImageAlt")}
              fill
              className="object-cover"
              sizes="(max-width: 1024px) 100vw, 50vw"
            />
          </div>
          <div className="min-w-0 lg:col-span-6">
            <SectionHeading
              id="ops-doc-sources-title"
              title={t("documentSources.heading")}
              description={t("documentSources.description")}
            />
            <div className="mt-8">
              <SourceChips
                items={SOURCES.map((s) => ({
                  icon: s.icon,
                  label: t(`documentSources.${s.key}`),
                }))}
              />
            </div>
          </div>
        </div>
      </SiteSection>

      {/* Section 2: Split Vertical Runbook Pipeline + Incident Query Console */}
      <SiteSection
        labelledBy="ops-flow-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-7">
            <SectionHeading
              id="ops-flow-title"
              title={t("howItWorks.heading")}
              description={t("howItWorks.description")}
            />
            <ol className="relative mt-10 space-y-6">
              <span
                aria-hidden="true"
                className="bg-site-border absolute top-5 bottom-5 left-5 hidden w-px sm:block"
              />
              {([1, 2, 3, 4] as const).map((n) => (
                <li
                  key={n}
                  className="relative flex flex-col gap-3 sm:flex-row sm:items-start sm:gap-5"
                >
                  <span className="border-site-border bg-site-surface text-site-accent-ink relative z-10 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border font-mono text-xs font-bold">
                    {String(n).padStart(2, "0")}
                  </span>
                  <div className="border-site-border bg-site-surface hover:border-site-accent min-w-0 flex-1 rounded-2xl border p-5 transition-colors">
                    <h3 className="text-site-ink text-base font-semibold">
                      {t(`howItWorks.step${n}Title`)}
                    </h3>
                    <p className="text-site-ink-muted mt-1.5 text-sm leading-6">
                      {t(`howItWorks.step${n}Body`)}
                    </p>
                  </div>
                </li>
              ))}
            </ol>
          </div>

          <div className="min-w-0 lg:col-span-5">
            <div className="border-site-border bg-site-surface rounded-2xl border p-6 md:p-7">
              <h2
                id="ops-queries-title"
                className="text-site-ink text-xl font-semibold tracking-tight"
              >
                {t("exampleQueries.heading")}
              </h2>
              <p className="text-site-ink-muted mt-2 text-sm leading-6">
                {t("exampleQueries.description")}
              </p>
              <div className="mt-6">
                <QueryList
                  items={[1, 2, 3].map((n) => `"${t(`exampleQueries.q${n}`)}"`)}
                />
              </div>
            </div>
          </div>
        </div>
      </SiteSection>

      {/* Section 3: Operational Challenges */}
      <SiteSection labelledBy="ops-problem-title" className="bg-site-surface">
        <SectionHeading
          id="ops-problem-title"
          title={t("problems.heading")}
          description={t("problems.description")}
        />
        <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-3">
          {PROBLEMS.map((item) => (
            <PatternCard
              key={item.key}
              icon={item.icon}
              pattern={item.pattern}
              title={t(`problems.${item.key}Title`)}
              description={t(`problems.${item.key}Body`)}
            />
          ))}
        </ul>
      </SiteSection>

      <SiteCtaPanel
        id="ops-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.primaryCta") }}
        secondary={{ href: links.requestDemo, label: t("cta.secondaryCta") }}
      />
    </div>
  );
}
