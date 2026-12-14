"use client";

import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  PrimaryLink,
  QueryList,
  SiteCtaPanel,
  SiteSplitHero,
  SourceChips,
} from "@/components/public/site/SiteBlocks";
import {
  MockAnswer,
  MockFrame,
  MockQuestion,
  MockSnippet,
} from "@/components/public/site/SiteMocks";
import {
  SectionHeading,
  SiteIcon,
  SiteSection,
  TEXT_LINK_ARROW_CLASS,
  TEXT_LINK_CLASS,
} from "@/components/public/site/primitives";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const PROBLEMS: readonly {
  key: "longContracts" | "repeatedQuestions" | "missedDeadlines";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "longContracts", icon: "description", pattern: "dots" },
  { key: "repeatedQuestions", icon: "forum", pattern: "grid" },
  { key: "missedDeadlines", icon: "event_busy", pattern: "concentric" },
];

const SOURCES = [
  { key: "customerContracts", icon: "groups" },
  { key: "vendorAgreements", icon: "storefront" },
  { key: "ndas", icon: "lock" },
  { key: "dpas", icon: "gavel" },
  { key: "termsOfService", icon: "verified_user" },
  { key: "legalGuidance", icon: "library_books" },
] as const;

const TRUST_ROWS = [
  { key: "deepLinking", icon: "link" },
  { key: "auditTrails", icon: "history" },
  { key: "accessControls", icon: "admin_panel_settings" },
] as const;

/** Legal solution page — Clause Verification & Contract Corpus layout. */
export function LegalSolutionPage() {
  const tp = useTranslations("public");
  const t = useTranslations("public.legal");
  const links = resolvePublicSiteLinks();

  return (
    <div className="bg-site-surface text-site-ink">
      <SiteSplitHero
        id="legal-hero-title"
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
          <PrimaryLink href={links.requestDemo} label={t("hero.primaryCta")} />
        }
        aside={
          <MockFrame>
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

      {/* Section 1: Clause Citation Inspector & Governance Controls */}
      <SiteSection
        labelledBy="legal-citations-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-center gap-12 lg:grid-cols-2">
          <MockFrame title={t("citations.viewerLabel")}>
            <MockSnippet
              label={t("citations.snippetLabel1")}
              body={t("citations.snippetBody1")}
            />
            <MockSnippet
              label={t("citations.snippetLabel2")}
              body={t("citations.snippetBody2")}
            />
          </MockFrame>
          <div>
            <SectionHeading
              id="legal-citations-title"
              title={t("citations.heading")}
              description={t("citations.description")}
            />
            <ul className="mt-8 space-y-4">
              {TRUST_ROWS.map((row) => (
                <li key={row.key} className="flex items-start gap-3">
                  <SiteIcon
                    name={row.icon}
                    className="text-site-accent mt-0.5 text-xl"
                  />
                  <p className="text-site-ink-muted text-sm leading-6">
                    <strong className="text-site-ink font-semibold">
                      {t(`citations.${row.key}Label`)}
                    </strong>{" "}
                    {t(`citations.${row.key}Detail`)}
                  </p>
                </li>
              ))}
            </ul>
            <div className="border-site-border bg-site-surface mt-8 rounded-2xl border p-5">
              <p className="text-site-ink flex items-center gap-2 text-sm font-semibold">
                <SiteIcon name="info" className="text-site-accent text-base" />
                {t("citations.responsibleUseLabel")}
              </p>
              <p className="text-site-ink-muted mt-2 text-sm leading-6">
                {t("citations.responsibleUseText")}
              </p>
              <PublicActionLink
                href={links.security}
                className={`${TEXT_LINK_CLASS} mt-3`}
              >
                <span>{t("citations.securityCta")}</span>
                <SiteIcon
                  name="arrow_forward"
                  className={TEXT_LINK_ARROW_CLASS}
                />
              </PublicActionLink>
            </div>
          </div>
        </div>
      </SiteSection>

      {/* Section 2: Split Contract Corpus + Legal Questions */}
      <SiteSection
        labelledBy="legal-doc-sources-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-6">
            <SectionHeading
              id="legal-doc-sources-title"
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
            <div className="border-site-border bg-site-surface mt-6 flex items-start gap-4 rounded-2xl border p-5">
              <span className="bg-site-success-soft text-site-success flex h-10 w-10 shrink-0 items-center justify-center rounded-xl">
                <SiteIcon name="bolt" className="text-xl" />
              </span>
              <div className="min-w-0">
                <p className="text-site-ink text-sm font-semibold">
                  {t("documentSources.instantIngestion")}
                </p>
                <p className="text-site-ink-muted mt-1 text-sm leading-6">
                  {t("documentSources.ingestionDesc")}
                </p>
              </div>
            </div>
          </div>

          <div className="min-w-0 lg:col-span-6">
            <div className="border-site-border bg-site-surface rounded-2xl border p-6 md:p-7">
              <h2
                id="legal-questions-title"
                className="text-site-ink text-2xl font-semibold tracking-tight"
              >
                {t("questions.heading")}
              </h2>
              <p className="text-site-ink-muted mt-2 text-sm leading-6">
                {t("questions.description")}
              </p>
              <div className="mt-6">
                <QueryList
                  items={[1, 2, 3].map((n) => `"${t(`questions.q${n}`)}"`)}
                />
              </div>
            </div>
          </div>
        </div>
      </SiteSection>

      {/* Section 3: Legal Bottlenecks */}
      <SiteSection labelledBy="legal-problem-title" className="bg-site-surface">
        <SectionHeading
          id="legal-problem-title"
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
        id="legal-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.secondaryCta") }}
      />
    </div>
  );
}
