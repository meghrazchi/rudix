import { describe, expect, it } from "vitest";

import { generateMetadata as cookiesMetadata } from "@/app/[locale]/(public)/legal/cookies/page";
import { buildLocalizedPublicMetadata } from "@/lib/public-site/seo";

describe("cookie policy metadata", () => {
  it("builds localized metadata for the cookie policy path", async () => {
    const metadata = await cookiesMetadata({
      params: Promise.resolve({ locale: "de" }),
    });

    expect(metadata).toEqual(
      buildLocalizedPublicMetadata({
        locale: "de",
        seoKey: "cookies",
        path: "/legal/cookies",
      }),
    );
    expect(String(metadata.alternates?.canonical)).toContain("/legal/cookies");
  });
});
