import { describe, expect, it } from "vitest";

import { generateMetadata } from "./page";

describe("security disclosure route metadata", () => {
  it("builds localized metadata for the route locale", async () => {
    const metadata = await generateMetadata({
      params: Promise.resolve({ locale: "de" }),
    });
    expect(metadata.title).toBeTruthy();
    expect(metadata.description).toBeTruthy();
    expect(JSON.stringify(metadata.alternates)).toContain(
      "/legal/security-disclosure",
    );
  });

  it("uses a different canonical for each locale", async () => {
    const en = await generateMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    const de = await generateMetadata({
      params: Promise.resolve({ locale: "de" }),
    });
    expect(en.alternates?.canonical).not.toEqual(de.alternates?.canonical);
  });
});
