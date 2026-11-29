import { afterEach, describe, expect, it } from "vitest";

import { resolvePublicSiteBaseUrl } from "@/lib/public-site/links";
import {
  buildLocalizedPublicMetadata,
  buildLocalizedPublicPath,
  buildPublicMetadata,
} from "@/lib/public-site/seo";
import { getSolutionAudienceBySlug } from "@/lib/public-site/solutions";
import { buildPublicOrganizationJsonLd } from "@/lib/public-site/structured-data";
import { SUPPORTED_LOCALES, type SupportedLocale } from "@/i18n/routing";

const original = process.env.NEXT_PUBLIC_PUBLIC_SITE_URL;

afterEach(() => {
  if (original === undefined) delete process.env.NEXT_PUBLIC_PUBLIC_SITE_URL;
  else process.env.NEXT_PUBLIC_PUBLIC_SITE_URL = original;
});

describe("resolvePublicSiteBaseUrl", () => {
  it("ignores a blank override and uses the configured app url", () => {
    process.env.NEXT_PUBLIC_PUBLIC_SITE_URL = "   ";
    expect(resolvePublicSiteBaseUrl()).toBe("http://localhost:3000");
  });

  it("prefers a configured public site url", () => {
    process.env.NEXT_PUBLIC_PUBLIC_SITE_URL = " https://site.test ";
    expect(resolvePublicSiteBaseUrl()).toBe("https://site.test");
  });
});

describe("seo helpers", () => {
  it("builds localized paths for empty, root and relative paths", () => {
    expect(buildLocalizedPublicPath("en", "")).toBe("/en");
    expect(buildLocalizedPublicPath("de", "/")).toBe("/de");
    expect(buildLocalizedPublicPath("fr", "pricing")).toBe("/fr/pricing");
  });

  it("falls back to the default locale for unknown locales", () => {
    const meta = buildPublicMetadata({
      locale: "xx" as SupportedLocale,
      title: "T",
      description: "D",
      path: "/pricing",
    });
    expect(meta.openGraph).toMatchObject({ locale: "en_US" });
    expect(meta.robots).toEqual({ index: true, follow: true });
  });

  it("builds noindex localized metadata and falls back for unknown locales", () => {
    const unknown = buildLocalizedPublicMetadata({
      locale: "xx" as SupportedLocale,
      seoKey: "home",
      path: "/",
      noIndex: true,
    });
    const en = buildLocalizedPublicMetadata({
      locale: "en",
      seoKey: "home",
      path: "/",
    });
    expect(unknown.title).toBe(en.title);
    expect(unknown.robots).toEqual({ index: false, follow: false });
    expect(en.robots).toEqual({ index: true, follow: true });
  });
});

describe("solutions", () => {
  it("returns null for an unknown slug", () => {
    expect(getSolutionAudienceBySlug("does-not-exist")).toBeNull();
  });
});

describe("buildPublicOrganizationJsonLd", () => {
  it("describes the organization and website for every locale", () => {
    process.env.NEXT_PUBLIC_PUBLIC_SITE_URL = "https://site.test";
    const jsonLd = buildPublicOrganizationJsonLd() as {
      "@graph": Array<Record<string, unknown>>;
    };
    const [org, site] = jsonLd["@graph"];
    expect(org["@type"]).toBe("Organization");
    expect(org["@id"]).toBe("https://site.test/#organization");
    expect(org.logo).toBe("https://site.test/brand/rudix-mark.svg");
    expect(site["@type"]).toBe("WebSite");
    expect(site.publisher).toEqual({
      "@id": "https://site.test/#organization",
    });
    expect(site.inLanguage as string[]).toHaveLength(SUPPORTED_LOCALES.length);
  });
});
