import enMessages from "@/i18n/messages/en.json";
import { DEFAULT_LOCALE } from "@/i18n/routing";
import { resolvePublicSiteBaseUrl } from "@/lib/public-site/links";
import {
  buildLocalizedPublicPath,
  PUBLIC_SITE_METADATA_DEFAULTS,
  type PublicSeoKey,
} from "@/lib/public-site/seo";
import { PUBLIC_SITEMAP_PATHS } from "@/lib/public-site/sitemap";

const PATH_TO_SEO_KEY: Record<string, PublicSeoKey> = {
  "/": "home",
  "/product": "product",
  "/solutions": "solutions",
  "/security": "security",
  "/pricing": "pricing",
  "/contact": "contact",
  "/changelog": "changelog",
  "/status": "status",
  "/legal/privacy": "privacy",
  "/legal/terms": "terms",
  "/legal/cookies": "cookies",
  "/legal/dpa": "dpa",
  "/legal/subprocessors": "subprocessors",
  "/legal/acceptable-use": "acceptableUse",
  "/legal/security-disclosure": "securityDisclosure",
  "/solutions/hr": "hr",
  "/solutions/support": "support",
  "/solutions/legal": "legal",
  "/solutions/compliance": "compliance",
  "/solutions/operations": "operations",
  "/solutions/research": "research",
  "/solutions/sales": "sales",
  "/solutions/internal-knowledge": "internalKnowledge",
  "/solutions/procurement": "procurement",
  "/solutions/client-portal": "clientPortal",
  "/solutions/risk-audit": "riskAudit",
  "/solutions/customer-success": "customerSuccess",
};

export function GET(): Response {
  const baseUrl = resolvePublicSiteBaseUrl();
  const sitemapUrl = new URL("/sitemap.xml", baseUrl).toString();
  const seoCopy = enMessages.public.seo as Record<
    PublicSeoKey,
    { title: string; description: string }
  >;

  const pageLines = PUBLIC_SITEMAP_PATHS.map((path) => {
    const url = new URL(
      buildLocalizedPublicPath(DEFAULT_LOCALE, path),
      baseUrl,
    ).toString();
    const seoKey = PATH_TO_SEO_KEY[path];
    const entry = seoKey ? seoCopy[seoKey] : undefined;
    if (entry) {
      return `- [${entry.title}](${url}): ${entry.description}`;
    }
    return `- [${url}](${url})`;
  }).join("\n");

  const body = `# ${PUBLIC_SITE_METADATA_DEFAULTS.siteName}

> ${PUBLIC_SITE_METADATA_DEFAULTS.defaultDescription}

This site is available in English, German, Spanish, French, Persian, and
Arabic. Localized versions of every page below are reachable by replacing the
locale segment (e.g. \`/en/...\` -> \`/de/...\`) or via ${sitemapUrl}, which
lists every localized URL with hreflang alternates.

## Pages

${pageLines}
`;

  return new Response(body, {
    headers: {
      "content-type": "text/markdown; charset=utf-8",
      "cache-control": "public, max-age=3600, s-maxage=86400",
    },
  });
}
