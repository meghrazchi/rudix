"use client";

import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  PrimaryLink,
  SecondaryLink,
  SiteCtaPanel,
  SiteSplitHero,
} from "@/components/public/site/SiteBlocks";
import {
  MockAnswer,
  MockFrame,
  MockQuestion,
} from "@/components/public/site/SiteMocks";
import {
  SectionHeading,
  SiteIcon,
  SiteSection,
  StatusPill,
} from "@/components/public/site/primitives";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const PROBLEMS: readonly {
  key: "scatteredHistory" | "renewalSurprises" | "playbookLag";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "scatteredHistory", icon: "folder_off", pattern: "dots" },
  { key: "renewalSurprises", icon: "event_busy", pattern: "hatch" },
  { key: "playbookLag", icon: "menu_book", pattern: "rings" },
];

const SOURCES = [
  { key: "onboardingPlaybooks", icon: "rocket_launch" },
  { key: "orderForms", icon: "description" },
  { key: "sows", icon: "gavel" },
  { key: "qbrDecks", icon: "insights" },
  { key: "handoffNotes", icon: "handshake" },
  { key: "releaseGuides", icon: "menu_book" },
] as const;

const LIFECYCLE_STEPS = [
  { key: "01", icon: "upload_file" },
  { key: "02", icon: "shield_person" },
  { key: "03", icon: "chat" },
  { key: "04", icon: "trending_up" },
] as const;

const QUERY_TAGS = ["SOW", "Renewal", "Onboarding"] as const;

/**
 * Customer Success solution page: account-lifecycle & QBR-brief layout
 * tailored to CSM onboarding, renewals, and executive business reviews.
 */
export function CustomerSuccessSolutionPage() {
  const tp = useTranslations("public");
  const t = useTranslations("public.customerSuccess");
  const links = resolvePublicSiteLinks();

  return (
    <div className="bg-site-surface text-site-ink">
      <SiteSplitHero
        id="customer-success-hero-title"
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
            <SecondaryLink
              href={links.solutions}
              label={t("hero.secondaryCta")}
            />
          </>
        }
        aside={
          <MockFrame title="Acme Corp · Enterprise">
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill tone="accent">SLA 99.95%</StatusPill>
              <StatusPill tone="neutral">60-day notice · Oct 15</StatusPill>
            </div>
            <MockQuestion>{t("hero.queryExample")}</MockQuestion>
            <MockAnswer
              label="Rudix"
              sources={[t("hero.citation1"), t("hero.citation2")]}
            >
              {t("hero.answerText")}
            </MockAnswer>
          </MockFrame>
        }
      />

      {/* Section 2: Connected Horizontal Customer Lifecycle Stepper */}
      <SiteSection
        labelledBy="customer-success-workflow-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="customer-success-workflow-title"
          title={t("workflow.heading")}
          description={t("workflow.description")}
          align="center"
        />
        <div className="relative mt-14">
          <div
            aria-hidden="true"
            className="bg-site-border absolute inset-x-[12%] top-6 hidden h-px md:block"
          />
          <ol className="relative grid grid-cols-1 gap-10 md:grid-cols-4 md:gap-6">
            {LIFECYCLE_STEPS.map((step) => (
              <li
                key={step.key}
                className="flex flex-col items-center text-center"
              >
                <span className="border-site-border bg-site-surface text-site-accent flex h-12 w-12 items-center justify-center rounded-full border">
                  <SiteIcon name={step.icon} className="text-xl" />
                </span>
                <span className="text-site-ink-subtle mt-4 font-mono text-[11px] font-semibold">
                  {step.key}
                </span>
                <h3 className="text-site-ink mt-1 text-base font-semibold">
                  {t(`workflow.step${step.key}Title`)}
                </h3>
                <p className="text-site-ink-muted mt-1.5 max-w-[16rem] text-sm leading-6">
                  {t(`workflow.step${step.key}Desc`)}
                </p>
              </li>
            ))}
          </ol>
        </div>
      </SiteSection>

      {/* Section 3: Asymmetric QBR Queries + Account Sources Grid */}
      <SiteSection
        labelledBy="customer-success-questions-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-7">
            <SectionHeading
              id="customer-success-questions-title"
              title={t("questions.heading")}
              description={t("questions.description")}
            />
            <ul className="mt-8 space-y-4">
              {([1, 2, 3] as const).map((n, index) => (
                <li
                  key={n}
                  className="border-site-border bg-site-surface hover:border-site-accent rounded-2xl border p-5 transition-colors"
                >
                  <div className="mb-2 flex items-center justify-between gap-3">
                    <StatusPill tone={index === 1 ? "accent" : "neutral"}>
                      {QUERY_TAGS[index]}
                    </StatusPill>
                    <SiteIcon
                      name="arrow_forward"
                      className="rtl-mirror text-site-ink-subtle text-base"
                    />
                  </div>
                  <p className="text-site-ink text-base leading-6 font-medium">
                    &ldquo;{t(`questions.q${n}`)}&rdquo;
                  </p>
                </li>
              ))}
            </ul>
          </div>

          <div className="min-w-0 lg:col-span-5">
            <h2
              id="customer-success-sources-title"
              className="text-site-ink text-2xl font-semibold tracking-tight"
            >
              {t("documentSources.heading")}
            </h2>
            <p className="text-site-ink-muted mt-3 text-sm leading-6">
              {t("documentSources.description")}
            </p>
            <ul className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2">
              {SOURCES.map((source) => (
                <li
                  key={source.key}
                  className="border-site-border bg-site-surface flex items-center gap-3 rounded-xl border px-4 py-3.5"
                >
                  <SiteIcon
                    name={source.icon}
                    className="text-site-accent shrink-0 text-lg"
                  />
                  <span className="text-site-ink text-sm font-medium">
                    {t(`documentSources.${source.key}`)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </SiteSection>

      {/* Section 4: Pattern Challenges */}
      <SiteSection
        labelledBy="customer-success-problem-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="customer-success-problem-title"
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
        id="customer-success-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.primaryCta") }}
        secondary={{ href: links.product, label: t("cta.secondaryCta") }}
        className="py-20 lg:py-28"
      />
    </div>
  );
}
