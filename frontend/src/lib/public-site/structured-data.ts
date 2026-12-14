import { resolvePublicSiteBaseUrl } from "@/lib/public-site/links";
import { PUBLIC_SITE_METADATA_DEFAULTS } from "@/lib/public-site/site-defaults";
import { getHtmlLang } from "@/lib/i18n-format";
import { SUPPORTED_LOCALES } from "@/i18n/routing";

export function buildPublicOrganizationJsonLd(): object {
  const baseUrl = resolvePublicSiteBaseUrl();
  const organizationId = new URL("/#organization", baseUrl).toString();

  return {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Organization",
        "@id": organizationId,
        name: PUBLIC_SITE_METADATA_DEFAULTS.siteName,
        url: baseUrl,
        logo: new URL("/brand/rudix-mark.svg", baseUrl).toString(),
        description: PUBLIC_SITE_METADATA_DEFAULTS.defaultDescription,
      },
      {
        "@type": "WebSite",
        "@id": new URL("/#website", baseUrl).toString(),
        name: PUBLIC_SITE_METADATA_DEFAULTS.siteName,
        url: baseUrl,
        publisher: { "@id": organizationId },
        inLanguage: SUPPORTED_LOCALES.map(getHtmlLang),
      },
      {
        "@type": "SoftwareApplication",
        "@id": new URL("/#software", baseUrl).toString(),
        name: PUBLIC_SITE_METADATA_DEFAULTS.siteName,
        applicationCategory: "BusinessApplication",
        operatingSystem: "Web, Self-Hosted",
        url: baseUrl,
        description: PUBLIC_SITE_METADATA_DEFAULTS.defaultDescription,
        publisher: { "@id": organizationId },
      },
    ],
  };
}

export function buildFaqJsonLd(
  items: { question: string; answer: string }[],
): object {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: items.map((item) => ({
      "@type": "Question",
      name: item.question,
      acceptedAnswer: {
        "@type": "Answer",
        text: item.answer,
      },
    })),
  };
}

export function buildBreadcrumbJsonLd(
  items: { label: string; href?: string }[],
): object {
  const baseUrl = resolvePublicSiteBaseUrl();

  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: items.map((item, index) => ({
      "@type": "ListItem",
      position: index + 1,
      name: item.label,
      ...(item.href
        ? { item: new URL(item.href, baseUrl).toString() }
        : undefined),
    })),
  };
}

export function buildProductPageJsonLd({
  name,
  description,
  path = "/product",
  featureList,
}: {
  name: string;
  description: string;
  path?: string;
  featureList: string[];
}): object {
  const baseUrl = resolvePublicSiteBaseUrl();
  const pageUrl = new URL(path, baseUrl).toString();
  const organizationId = new URL("/#organization", baseUrl).toString();
  const websiteId = new URL("/#website", baseUrl).toString();

  return {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "WebPage",
        "@id": `${pageUrl}#webpage`,
        url: pageUrl,
        name,
        description,
        isPartOf: { "@id": websiteId },
        about: { "@id": `${pageUrl}#product` },
      },
      {
        "@type": "SoftwareApplication",
        "@id": `${pageUrl}#product`,
        name: PUBLIC_SITE_METADATA_DEFAULTS.siteName,
        applicationCategory: "BusinessApplication",
        applicationSubCategory: "AI Document Q&A and Enterprise RAG",
        operatingSystem: "Web, Self-Hosted, Docker",
        url: pageUrl,
        description,
        featureList,
        publisher: { "@id": organizationId },
      },
    ],
  };
}

export function buildSolutionsCollectionJsonLd({
  name,
  description,
  path = "/solutions",
  items,
}: {
  name: string;
  description: string;
  path?: string;
  items: { name: string; description: string; href: string }[];
}): object {
  const baseUrl = resolvePublicSiteBaseUrl();
  const pageUrl = new URL(path, baseUrl).toString();
  const websiteId = new URL("/#website", baseUrl).toString();

  return {
    "@context": "https://schema.org",
    "@type": "CollectionPage",
    "@id": `${pageUrl}#collection`,
    url: pageUrl,
    name,
    description,
    isPartOf: { "@id": websiteId },
    mainEntity: {
      "@type": "ItemList",
      numberOfItems: items.length,
      itemListElement: items.map((item, index) => ({
        "@type": "ListItem",
        position: index + 1,
        name: item.name,
        description: item.description,
        url: new URL(item.href, baseUrl).toString(),
      })),
    },
  };
}
