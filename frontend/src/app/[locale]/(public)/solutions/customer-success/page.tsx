import { PublicMarketingLayout } from "@/components/public/PublicMarketingLayout";
import { CustomerSuccessSolutionPage } from "@/components/public/pages/CustomerSuccessSolutionPage";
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
    seoKey: "customerSuccess",
    path: "/solutions/customer-success",
  });
}

export default function CustomerSuccessSolutionRoute({
  params,
}: Partial<PublicRouteParams>) {
  useRequestLocale(params);

  return (
    <PublicMarketingLayout
      pageLabel="Customer Success solution page"
      theme="system"
    >
      <CustomerSuccessSolutionPage />
    </PublicMarketingLayout>
  );
}
