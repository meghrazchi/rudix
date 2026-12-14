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
  key: "evidenceGaps" | "exceptionDrift" | "auditFatigue";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "evidenceGaps", icon: "folder_off", pattern: "diagonal" },
  { key: "exceptionDrift", icon: "warning", pattern: "diamonds" },
  { key: "auditFatigue", icon: "fact_check", pattern: "crosshair" },
];

const SOURCES = [
  { key: "controlMatrices", icon: "fact_check" },
  { key: "riskRegisters", icon: "warning" },
  { key: "exceptionLogs", icon: "policy" },
  { key: "auditReports", icon: "description" },
  { key: "vendorReviews", icon: "verified_user" },
  { key: "boardDecks", icon: "library_books" },
] as const;

const WORKFLOW_STEPS = ["01", "02", "03", "04"] as const;

const AUDIT_CONTROLS = [
  {
    id: "EX-412",
    entity: "EMEA Payments",
    source: "Q4_Exception_Register.pdf",
    tone: "accent" as const,
    status: "Open · Dec 20",
  },
  {
    id: "EX-418",
    entity: "APAC Operations",
    source: "EMEA_Access_Review_2026.docx",
    tone: "success" as const,
    status: "Compensating Control",
  },
  {
    id: "CTRL-09",
    entity: "Global Core ERP",
    source: "Internal_Audit_2026_Q3.pdf",
    tone: "success" as const,
    status: "Evidence Verified",
  },
] as const;

/**
 * Risk & Audit solution page: control-matrix and audit-trail layout tailored
 * to internal audit and enterprise risk workflows.
 */
export function RiskAuditSolutionPage() {
  const tp = useTranslations("public");
  const t = useTranslations("public.riskAudit");
  const links = resolvePublicSiteLinks();

  return (
    <div className="bg-site-surface text-site-ink">
      <SiteSplitHero
        id="risk-audit-hero-title"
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
              href={links.security}
              label={t("hero.secondaryCta")}
            />
          </>
        }
        aside={
          <MockFrame title={t("documentSources.exceptionLogs")}>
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

      {/* Section 2: Split Evidence Scope + Live Control Matrix */}
      <SiteSection
        labelledBy="risk-audit-sources-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-5">
            <SectionHeading
              id="risk-audit-sources-title"
              title={t("documentSources.heading")}
              description={t("documentSources.description")}
            />
            <ul className="divide-site-border border-site-border mt-8 divide-y border-y">
              {SOURCES.map((source) => (
                <li
                  key={source.key}
                  className="flex items-center gap-3 py-3 text-sm font-medium"
                >
                  <SiteIcon
                    name={source.icon}
                    className="text-site-accent shrink-0 text-lg"
                  />
                  <span className="text-site-ink">
                    {t(`documentSources.${source.key}`)}
                  </span>
                </li>
              ))}
            </ul>
          </div>

          <div className="min-w-0 lg:col-span-7">
            <div className="border-site-border bg-site-surface overflow-hidden rounded-2xl border">
              <div className="border-site-border bg-site-canvas flex items-center justify-between border-b px-5 py-3.5">
                <span className="text-site-ink text-xs font-semibold tracking-wider uppercase">
                  {t("documentSources.controlMatrices")}
                </span>
                <StatusPill tone="success">
                  <span className="bg-site-success h-1.5 w-1.5 rounded-full" />
                  Tenant-Scoped
                </StatusPill>
              </div>
              <ul className="divide-site-border divide-y">
                {AUDIT_CONTROLS.map((row) => (
                  <li
                    key={row.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-5 py-4"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="bg-site-accent-soft text-site-accent-ink rounded px-1.5 py-0.5 font-mono text-[11px] font-semibold">
                          {row.id}
                        </span>
                        <span className="text-site-ink text-sm font-semibold">
                          {row.entity}
                        </span>
                      </div>
                      <p className="text-site-ink-subtle mt-1 font-mono text-xs">
                        {row.source}
                      </p>
                    </div>
                    <StatusPill tone={row.tone}>{row.status}</StatusPill>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </SiteSection>

      {/* Section 3: Pattern Risk Challenges */}
      <SiteSection
        labelledBy="risk-audit-problem-title"
        className="bg-site-surface border-site-border border-b"
      >
        <SectionHeading
          id="risk-audit-problem-title"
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

      {/* Section 4: Split Vertical Audit Trail + Auditor Questions */}
      <SiteSection
        labelledBy="risk-audit-workflow-title"
        className="bg-site-surface border-site-border border-b"
      >
        <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-6">
            <SectionHeading
              id="risk-audit-workflow-title"
              title={t("workflow.heading")}
              description={t("workflow.description")}
            />
            <ol className="relative mt-10 space-y-6 ps-10">
              <div
                aria-hidden="true"
                className="bg-site-accent/20 absolute start-[13px] top-3 bottom-3 w-px"
              />
              {WORKFLOW_STEPS.map((key) => (
                <li key={key} className="relative">
                  <span className="bg-site-accent text-site-on-accent absolute -start-10 top-0.5 flex h-7 w-7 items-center justify-center rounded-full font-mono text-xs font-medium">
                    {key}
                  </span>
                  <h3 className="text-site-ink text-base font-semibold">
                    {t(`workflow.step${key}Title`)}
                  </h3>
                  <p className="text-site-ink-muted mt-1 text-sm leading-6">
                    {t(`workflow.step${key}Desc`)}
                  </p>
                </li>
              ))}
            </ol>
          </div>

          <div className="min-w-0 lg:col-span-6">
            <div className="border-site-border bg-site-canvas/50 rounded-2xl border p-6 sm:p-8">
              <h2
                id="risk-audit-questions-title"
                className="text-site-ink text-2xl font-semibold tracking-tight"
              >
                {t("questions.heading")}
              </h2>
              <p className="text-site-ink-muted mt-2 text-sm leading-6">
                {t("questions.description")}
              </p>
              <ul className="mt-6 space-y-3">
                {([1, 2, 3] as const).map((n) => (
                  <li
                    key={n}
                    className="border-site-border bg-site-surface flex items-start gap-3 rounded-xl border p-4"
                  >
                    <SiteIcon
                      name="search"
                      className="text-site-accent mt-0.5 shrink-0 text-lg"
                    />
                    <span className="text-site-ink text-sm leading-6 font-medium">
                      &ldquo;{t(`questions.q${n}`)}&rdquo;
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </SiteSection>

      <SiteCtaPanel
        id="risk-audit-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.primaryCta") }}
        secondary={{ href: links.security, label: t("cta.secondaryCta") }}
        className="py-20 lg:py-28"
      />
    </div>
  );
}
