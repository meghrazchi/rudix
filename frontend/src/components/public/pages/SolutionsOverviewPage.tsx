"use client";

import { useLocale, useTranslations } from "next-intl";

import {
  PrimaryLink,
  SecondaryLink,
  SiteCtaPanel,
  SiteSplitHero,
} from "@/components/public/site/SiteBlocks";
import { SolutionsQuestionMatrixSection } from "@/components/public/solutions/SolutionsQuestionMatrixSection";
import { SolutionsSharedValueSection } from "@/components/public/solutions/SolutionsSharedValueSection";
import { SolutionsUseCasesSection } from "@/components/public/solutions/SolutionsUseCasesSection";
import { SolutionsWorkflowSection } from "@/components/public/solutions/SolutionsWorkflowSection";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";
import { buildSolutionsCollectionJsonLd } from "@/lib/public-site/structured-data";

const SOLUTION_CATALOG = [
  { key: "knowledge", path: "/solutions/internal-knowledge" },
  { key: "hr", path: "/solutions/hr" },
  { key: "operations", path: "/solutions/operations" },
  { key: "research", path: "/solutions/research" },
  { key: "legal", path: "/solutions/legal" },
  { key: "compliance", path: "/solutions/compliance" },
  { key: "procurement", path: "/solutions/procurement" },
  { key: "riskAudit", path: "/solutions/risk-audit" },
  { key: "sales", path: "/solutions/sales" },
  { key: "support", path: "/solutions/support" },
  { key: "portal", path: "/solutions/client-portal" },
  { key: "customerSuccess", path: "/solutions/customer-success" },
] as const;

/** Solutions overview (Stitch public site redesign). */
export function SolutionsOverviewPage() {
  const locale = useLocale();
  const tp = useTranslations("public");
  const t = useTranslations("public.solutions");
  const tSeo = useTranslations("public.seo.solutions");
  const links = resolvePublicSiteLinks();
  const collectionJsonLd = buildSolutionsCollectionJsonLd({
    name: tSeo("title"),
    description: tSeo("description"),
    path: `/${locale}/solutions`,
    items: SOLUTION_CATALOG.map((item) => ({
      name: t(`cards.items.${item.key}.title`),
      description: t(`cards.items.${item.key}.description`),
      href: `/${locale}${item.path}`,
    })),
  });

  return (
    <div className="bg-site-surface text-site-ink">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(collectionJsonLd).replace(/</g, "\\u003c"),
        }}
      />
      <SiteSplitHero
        id="solutions-hero-title"
        className="from-site-canvas to-site-surface bg-gradient-to-b"
        breadcrumb={[
          { label: tp("home"), href: "/" },
          { label: tp("breadcrumb.solutions") },
        ]}
        badge={t("hero.badge")}
        title={t("hero.heading")}
        description={t("hero.description")}
        actions={
          <>
            <PrimaryLink
              href={links.product}
              label={t("hero.explorePlatformCta")}
            />
            <SecondaryLink href={links.docs} label={t("hero.viewApiDocsCta")} />
          </>
        }
      />

      <SolutionsUseCasesSection />

      <SolutionsSharedValueSection />

      <SolutionsWorkflowSection />

      <SolutionsQuestionMatrixSection />

      <SiteCtaPanel
        id="solutions-cta-title"
        title={t("cta.heading")}
        description={t("cta.description")}
        primary={{ href: links.requestDemo, label: t("cta.primaryCta") }}
        secondary={{ href: links.product, label: t("cta.secondaryCta") }}
        className="py-20 lg:py-28"
      />
    </div>
  );
}
