"use client";

import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  PrimaryLink,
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
  SiteIcon,
  SiteSection,
} from "@/components/public/site/primitives";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const PROBLEMS: readonly {
  key: "repeatedQuestions" | "scatteredDocs" | "handoffs";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "repeatedQuestions", icon: "forum", pattern: "dots" },
  { key: "scatteredDocs", icon: "folder_off", pattern: "grid" },
  { key: "handoffs", icon: "transfer_within_a_station", pattern: "concentric" },
];

const SOURCES = [
  { key: "onboardingGuides", icon: "rocket_launch" },
  { key: "apiDocumentation", icon: "code" },
  { key: "implementationGuides", icon: "build" },
  { key: "knowledgeBase", icon: "support_agent" },
  { key: "productGuides", icon: "menu_book" },
  { key: "enablementMaterials", icon: "handshake" },
] as const;

const USE_CASES: readonly {
  key:
    | "customerOnboarding"
    | "implementationDocs"
    | "partnerEnablement"
    | "supportKnowledge"
    | "accountHandoff";
  icon: string;
  pattern: PatternVariant;
  spanClass: string;
}[] = [
  {
    key: "customerOnboarding",
    icon: "person_add",
    pattern: "diagonal",
    spanClass: "lg:col-span-3",
  },
  {
    key: "implementationDocs",
    icon: "integration_instructions",
    pattern: "rings",
    spanClass: "lg:col-span-3",
  },
  {
    key: "partnerEnablement",
    icon: "diversity_3",
    pattern: "diamonds",
    spanClass: "lg:col-span-2",
  },
  {
    key: "supportKnowledge",
    icon: "support_agent",
    pattern: "crosshair",
    spanClass: "lg:col-span-2",
  },
  {
    key: "accountHandoff",
    icon: "sync_alt",
    pattern: "hatch",
    spanClass: "lg:col-span-2",
  },
];

const WORKFLOW_STEPS: readonly {
  key: "01" | "02" | "03" | "04";
  pattern: PatternVariant;
}[] = [
  { key: "01", pattern: "diagonal" },
  { key: "02", pattern: "rings" },
  { key: "03", pattern: "diamonds" },
  { key: "04", pattern: "crosshair" },
];

const EXAMPLES = [1, 2] as const;

/** Client portal solution page — Bento Use-Cases & Self-Service Hub layout. */
export function ClientPortalSolutionPage() {
  const tp = useTranslations("public");
  const t = useTranslations("public.clientPortal");
  const links = resolvePublicSiteLinks();

  const related = [
    { label: t("related.support"), href: "/solutions/support" },
    { label: t("related.sales"), href: "/solutions/sales" },
    {
      label: t("related.internalKnowledge"),
      href: "/solutions/internal-knowledge",
    },
    { label: t("related.security"), href: "/security" },
  ];

  return (
    <div className="bg-site-surface text-site-ink">
      <SiteSplitHero
        id="cp-hero-title"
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
          <MockFrame title={t("hero.mockPanelLabel")}>
            <div>
              <p className="text-site-ink-subtle mb-1.5 text-end text-xs font-medium">
                {t("hero.mockCustomerLabel")}
              </p>
              <MockQuestion>{t("hero.mockQuestion")}</MockQuestion>
            </div>
            <MockAnswer
              label={t("hero.mockAnswerLabel")}
              sources={[t("hero.mockTag1"), t("hero.mockTag2")]}
            >
              {t("hero.mockAnswer")}
            </MockAnswer>
          </MockFrame>
        }
      />

      {/* Section 1: 5-card Bento Grid of External Portal Use Cases */}
      <SiteSection
        labelledBy="cp-usecases-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="cp-usecases-title"
          title={t("useCases.heading")}
          description={t("useCases.description")}
        />
        <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-6">
          {USE_CASES.map((u) => (
            <PatternCard
              key={u.key}
              icon={u.icon}
              pattern={u.pattern}
              className={u.spanClass}
              title={t(`useCases.${u.key}Title`)}
              description={t(`useCases.${u.key}Body`)}
            />
          ))}
        </ul>
      </SiteSection>

      {/* Section 2: Live Customer Q&A Previews */}
      <SiteSection
        labelledBy="cp-queries-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="cp-queries-title"
          title={t("exampleQueries.heading")}
        />
        <ul className="mt-10 grid grid-cols-1 gap-5 lg:grid-cols-2">
          {EXAMPLES.map((n) => (
            <li
              key={n}
              className="border-site-border bg-site-surface hover:border-site-accent min-w-0 space-y-4 rounded-2xl border p-5 transition-colors md:p-6"
            >
              <MockQuestion>{t(`exampleQueries.q${n}`)}</MockQuestion>
              <MockAnswer
                label={t("exampleQueries.answerLabel")}
                sources={[
                  t(`exampleQueries.source${n}a`),
                  t(`exampleQueries.source${n}b`),
                ]}
              >
                {t(`exampleQueries.a${n}`)}
              </MockAnswer>
            </li>
          ))}
        </ul>
      </SiteSection>

      {/* Section 3: Split Portal Sources + 2x2 Publishing Workflow */}
      <SiteSection
        labelledBy="cp-doc-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-5">
            <SectionHeading
              id="cp-doc-title"
              title={t("documentSources.heading")}
              description={t("documentSources.description")}
            />
            <ul className="mt-6 space-y-3">
              {[0, 1, 2, 3].map((n) => (
                <li key={n} className="flex items-start gap-2.5">
                  <SiteIcon
                    name="check"
                    className="text-site-accent mt-0.5 shrink-0 text-base"
                  />
                  <span className="text-site-ink-muted text-sm leading-6">
                    {t(`documentSources.feature${n}`)}
                  </span>
                </li>
              ))}
            </ul>
            <div className="mt-8">
              <SourceChips
                items={SOURCES.map((s) => ({
                  icon: s.icon,
                  label: t(`documentSources.${s.key}`),
                }))}
              />
            </div>
          </div>

          <div className="min-w-0 lg:col-span-7">
            <h2
              id="cp-workflow-title"
              className="text-site-ink text-2xl font-semibold tracking-tight"
            >
              {t("workflow.heading")}
            </h2>
            <p className="text-site-ink-muted mt-2 text-sm leading-6">
              {t("workflow.description")}
            </p>
            <ol className="mt-8 grid grid-cols-1 gap-5 sm:grid-cols-2">
              {WORKFLOW_STEPS.map((step) => (
                <PatternCard
                  key={step.key}
                  badge={t(`workflow.step${step.key}Label`)}
                  pattern={step.pattern}
                  title={t(`workflow.step${step.key}Title`)}
                  description={t(`workflow.step${step.key}Body`)}
                />
              ))}
            </ol>
          </div>
        </div>
      </SiteSection>

      {/* Section 4: Friction Solved + Related Solutions */}
      <SiteSection labelledBy="cp-problem-title" className="bg-site-surface">
        <SectionHeading
          id="cp-problem-title"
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

        <div className="border-site-border mt-16 border-t pt-12">
          <SectionHeading
            id="cp-related-title"
            title={t("related.heading")}
            align="center"
          />
          <ul className="mt-8 flex flex-wrap justify-center gap-3">
            {related.map((r) => (
              <li key={r.href}>
                <PublicActionLink
                  href={r.href}
                  className="border-site-border bg-site-surface text-site-ink hover:border-site-accent inline-flex h-11 items-center gap-2 rounded-full border px-5 text-sm font-medium transition-colors"
                >
                  {r.label}
                  <SiteIcon
                    name="arrow_forward"
                    className="rtl-mirror text-site-ink-subtle text-base"
                  />
                </PublicActionLink>
              </li>
            ))}
          </ul>
          <div className="border-site-border bg-site-surface mx-auto mt-10 flex max-w-3xl items-start gap-2 rounded-2xl border p-5">
            <SiteIcon
              name="info"
              className="text-site-accent mt-0.5 text-base"
            />
            <p className="text-site-ink-muted text-sm leading-6">
              {t("cta.disclaimer")}
            </p>
          </div>
        </div>
      </SiteSection>

      <SiteCtaPanel
        id="cp-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.primaryCta") }}
      />
    </div>
  );
}
