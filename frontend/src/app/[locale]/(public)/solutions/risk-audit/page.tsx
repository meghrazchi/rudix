import { PublicMarketingLayout } from "@/components/public/PublicMarketingLayout";
import { RiskAuditSolutionPage } from "@/components/public/pages/RiskAuditSolutionPage";
import { buildLocalizedPublicMetadata } from "@/lib/public-site/seo";
import type { SupportedLocale } from "@/i18n/routing";
import { useRequestLocale } from "@/i18n/request-locale";

type PublicRouteParams = {
  params: Promise<{ locale: string }>;
};

export async function generateMetadata({ params }: PublicRouteParams) {
  const { locale } = await params;
  return buildLocalizedPublicMetadata({
    locale: locale as SupportedLocale,
    seoKey: "riskAudit",
    path: "/solutions/risk-audit",
  });
}

export default function RiskAuditSolutionRoute({
  params,
}: Partial<PublicRouteParams>) {
  useRequestLocale(params);

  return (
    <PublicMarketingLayout
      pageLabel="Risk & Audit solution page"
      theme="system"
    >
      <RiskAuditSolutionPage />
    </PublicMarketingLayout>
  );
}
