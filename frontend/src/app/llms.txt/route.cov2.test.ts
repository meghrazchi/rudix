import { afterEach, describe, expect, it } from "vitest";

import { GET } from "@/app/llms.txt/route";
import { PUBLIC_SITEMAP_PATHS } from "@/lib/public-site/sitemap";

const original = process.env.NEXT_PUBLIC_PUBLIC_SITE_URL;

afterEach(() => {
  if (original === undefined) delete process.env.NEXT_PUBLIC_PUBLIC_SITE_URL;
  else process.env.NEXT_PUBLIC_PUBLIC_SITE_URL = original;
});

describe("GET /llms.txt", () => {
  it("serves cacheable markdown listing the default-locale public pages", async () => {
    process.env.NEXT_PUBLIC_PUBLIC_SITE_URL = "https://site.test";
    const response = GET();
    expect(response.headers.get("content-type")).toBe(
      "text/markdown; charset=utf-8",
    );
    expect(response.headers.get("cache-control")).toBe(
      "public, max-age=3600, s-maxage=86400",
    );
    const body = await response.text();
    expect(body.startsWith("# ")).toBe(true);
    expect(body).toContain("https://site.test/sitemap.xml");
    expect(body).toContain("](https://site.test/en):");
    expect(body).toContain("](https://site.test/en/solutions/risk-audit):");
    expect(body).toContain(
      "](https://site.test/en/solutions/customer-success):",
    );
    expect(body.match(/^- \[/gm)).toHaveLength(PUBLIC_SITEMAP_PATHS.length);
    expect(body).not.toContain("/app");
  });
});
