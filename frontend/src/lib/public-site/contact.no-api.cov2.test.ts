import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => ({ apiUrl: "  " }),
}));

import { resolveContactSubmissionConfig } from "@/lib/public-site/contact";
import type { PublicSiteLinks } from "@/lib/public-site/links";

beforeEach(() => {
  for (const key of [
    "NEXT_PUBLIC_CONTACT_SUBMIT_API_URL",
    "NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO",
    "NEXT_PUBLIC_CONTACT_SUBMIT_EXTERNAL_URL",
    "NEXT_PUBLIC_SUPPORT_EMAIL",
  ]) {
    delete process.env[key];
  }
});

describe("resolveContactSubmissionConfig without any channel", () => {
  it("is unavailable when the runtime api url is blank and nothing else is set", () => {
    const result = resolveContactSubmissionConfig({
      contact: "/contact",
      requestDemo: "/contact",
    } as PublicSiteLinks);
    expect(result).toMatchObject({
      mode: "unavailable",
      apiEndpoint: null,
      mailtoAddress: null,
      externalSubmitUrl: null,
    });
  });
});
